"""The FMS package: how stories reach the app (owner 2026-11-19: "I want app to follow the standard only").

The app reads one FMS index per build. Content reaches it only when a builder uploads a package in FMS (Launch →
Content → app → a folder or zip) and publishes it. AssetForge's part is the package `vn-catalog`: the whole signed
publish tree, laid out exactly as it was in the bucket (`catalog/`, `stories/`, `blobs/`, `delivery/`), keys relative
to the package root, the Ed25519 signature intact end to end. FMS never edits a file, so every package is complete
(every object the catalog reaches, not just the new ones) and `catalogSequence` keeps rising across exports.

The package lives in `$ASSETFORGE_HOME/backend/package/`: a folder the publisher writes through `LocalClient`, the
same code path as R2 (`backend.publish`, home refresh, verify). Its own `catalog/staging/current.json` is the
sequence source, so continuity never depends on a bucket. `export` adds releases to it, checks it, and writes a copy
plus a `.zip` to drop into FMS. Writing to the R2 bucket directly (`backend publish/promote`) is the legacy path.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from assetforge.core.util import utcnow
from assetforge.errors import InvalidInputError, PolicyError, PublishError
from assetforge.publish import backend
from assetforge.publish.r2 import R2Config, Store
from assetforge.story import catalog_sign

NAME = "vn-catalog"
BUCKET = "fms-package"
CHANNEL = backend.STAGING  # the package carries one channel; FMS versions and promotes packages itself
ROOTS = ("catalog", "stories", "blobs", "delivery")
KEY = re.compile(r"^[A-Za-z0-9._/-]+$")
STORED = (".webp", ".png", ".jpg", ".jpeg", ".ogg", ".m4a", ".mp4", ".mp3", ".zip")  # already compressed
ZIP_TIME = (2026, 1, 1, 0, 0, 0)  # fixed, so the same tree always zips to the same bytes


class _Error(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class LocalClient:
    """The boto3 calls `r2.Store` makes, over a local folder (key = path below it). Writes are atomic; `IfNoneMatch`
    is honoured, so history stays create-only as in a bucket."""

    def __init__(self, root: Path, bucket: str = BUCKET) -> None:
        self.root, self.bucket = Path(root).resolve(), bucket

    def _path(self, bucket: str, key: str) -> Path:
        if bucket != self.bucket:
            raise _Error("NoSuchBucket", 404)
        if not key or key.startswith("/") or any(part in ("", ".", "..") for part in key.split("/")):
            raise _Error("InvalidArgument", 400)
        return self.root / key

    def head_bucket(self, Bucket: str) -> dict[str, Any]:  # noqa: N803 - boto3's names
        self._path(Bucket, "x")
        return {}

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        p = self._path(Bucket, Key)
        if not p.is_file():
            raise _Error("404", 404)
        return {"ContentLength": p.stat().st_size, "Metadata": {}}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        p = self._path(Bucket, Key)
        if not p.is_file():
            raise _Error("NoSuchKey", 404)
        return {"Body": io.BytesIO(p.read_bytes())}

    def put_object(self, Bucket: str, Key: str, Body: bytes, ContentType: str, CacheControl: str,  # noqa: N803
                   Metadata: dict[str, str], **extra: Any) -> None:  # fmt: skip
        p = self._path(Bucket, Key)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".put-")
        with os.fdopen(fd, "wb") as handle:
            handle.write(Body)
        if extra.get("IfNoneMatch") == "*":
            try:
                os.link(tmp, p)  # fails if the key exists: create-only, atomically
            except FileExistsError:
                raise _Error("PreconditionFailed", 412) from None
            finally:
                os.unlink(tmp)
            return
        os.replace(tmp, p)

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self._path(Bucket, Key).unlink(missing_ok=True)

    def list_objects_v2(self, Bucket: str, Prefix: str = "", ContinuationToken: str | None = None) -> dict[str, Any]:  # noqa: N803
        self._path(Bucket, "x")
        rows = []
        if self.root.is_dir():
            for p in sorted(self.root.rglob("*")):
                if p.is_file() and not p.name.startswith(".put-"):
                    key = p.relative_to(self.root).as_posix()
                    if key.startswith(Prefix):
                        rows.append({"Key": key, "Size": p.stat().st_size})
        return {"Contents": rows, "IsTruncated": False}


def package_dir(home: Path) -> Path:
    return backend.backend_dir(home) / "package"


def exports_dir(home: Path) -> Path:
    return Path(home) / "exports" / "fms"


def _cfg() -> R2Config:
    return R2Config(bucket=BUCKET, account_id="local", access_key="-", secret_key="-", source="fms-package", prefix="")


def open_store(home: Path) -> Store:
    return Store(LocalClient(package_dir(home)), _cfg())


def client_cfg(home: Path) -> tuple[LocalClient, R2Config]:
    return LocalClient(package_dir(home)), _cfg()


def _log(home: Path, line: dict[str, Any]) -> None:
    path = backend.backend_dir(home) / "package-log.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps({"at": utcnow(), **line}, ensure_ascii=False) + "\n")


def _payload(envelope: bytes, home: Path) -> dict[str, Any]:
    return catalog_sign.verify(json.loads(envelope), catalog_sign.load_public(home))


def status(home: Path) -> dict[str, Any]:
    """The package as it stands: its sequence and each story's current release. Local only, reads only."""
    root = package_dir(home)
    current = root / backend.index_key(CHANNEL)
    out: dict[str, Any] = {"path": str(root), "exists": current.is_file(), "name": NAME, "sequence": 0, "stories": [],
                           "exports": str(exports_dir(home)), "last_export": None}  # fmt: skip
    if current.is_file():
        payload = _payload(current.read_bytes(), home)
        out["sequence"] = payload["catalogSequence"]
        out["generatedAt"] = payload.get("generatedAt")
        out["stories"] = [{"storyId": s["storyId"], "current": s["current"], "status": s["status"]} for s in payload["stories"]]
    try:
        lines = (backend.backend_dir(home) / "package-log.jsonl").read_text().splitlines()
        out["last_export"] = next((json.loads(x) for x in reversed(lines) if '"export"' in x), None)
    except (OSError, ValueError):
        pass
    return out


def init(home: Path, base: Path) -> dict[str, Any]:
    """Start the package from the last tree FMS was given (a folder or a zip), so the next export continues its
    sequence. Refused when a package already exists, or when the base is not signed with this library's key."""
    if (package_dir(home) / backend.index_key(CHANNEL)).is_file():
        raise PolicyError("The package already exists", hint=f"It is in {package_dir(home)}; exports continue from it")
    base = Path(base).expanduser().resolve()
    tmp = package_dir(home).with_name("package.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    if base.is_file() and base.suffix == ".zip":
        with zipfile.ZipFile(base) as z:
            for name in z.namelist():
                if not name.endswith("/"):
                    check_key(name)  # also refuses absolute paths and `..` before anything is extracted
            z.extractall(tmp)
    elif base.is_dir():
        _clone_tree(base, tmp, [p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()])
    else:
        raise InvalidInputError(f"{base} is neither a folder nor a .zip")
    current = tmp / backend.index_key(CHANNEL)
    if not current.is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        raise InvalidInputError(f"{base} has no {backend.index_key(CHANNEL)}", hint="Give the tree last uploaded to FMS")
    try:
        sequence = _payload(current.read_bytes(), home)["catalogSequence"]
    except Exception as exc:  # noqa: BLE001 - any failure here means "not ours"
        shutil.rmtree(tmp, ignore_errors=True)
        raise PolicyError(f"The base catalog does not verify with this library's key: {exc}") from exc
    tmp.rename(package_dir(home))
    _log(home, {"command": "init", "base": str(base), "sequence": sequence})
    return {"path": str(package_dir(home)), "sequence": sequence, "base": str(base)}


def check_key(key: str) -> None:
    """FMS's rules for a package path: one of the four roots, only A-Z a-z 0-9 . - _ /, no root starting with `_`,
    no empty, `.` or `..` part."""
    parts = key.split("/")
    if not KEY.match(key) or parts[0] not in ROOTS or any(p in ("", ".", "..") for p in parts):
        raise PolicyError(f"Not a valid package path: {key!r}", hint="Paths use A-Z a-z 0-9 . - _ / under catalog/ stories/ blobs/ delivery/")


def export(*, home: Path, releases: list[Path] | None = None, out: Path | None = None, zip_: bool = True, deep: bool = False,
           fresh: bool = False) -> dict[str, Any]:  # fmt: skip
    """Add `releases` to the package (each one that is not already current: publish to the package's staging
    channel, sequence + 1, home refreshed), check every object the catalog reaches, and write the package to
    `out/vn-catalog-<seq>/` and `out/vn-catalog-<seq>.zip` for FMS. With no releases: export the package as it is
    (the home document is brought in step first). Never touches R2."""
    root = package_dir(home)
    current = root / backend.index_key(CHANNEL)
    if not current.is_file() and not fresh:
        raise PolicyError("There is no package yet, so the next sequence is unknown",
                          hint="`backend export --base DIR` with the last tree given to FMS (keeps its sequence), "
                               "or --fresh to start a new package at sequence 1")  # fmt: skip
    client, cfg = client_cfg(home)
    store = Store(client, cfg)
    before = status(home)["sequence"]
    receipts = []
    for release in releases or []:
        r = backend.publish(Path(release), yes=True, home=home, client=client, cfg=cfg, channel=CHANNEL, records=False)
        receipts.append({k: r.get(k) for k in ("story", "release", "sequence", "uploaded", "uploaded_bytes", "skipped", "unchanged", "change")})
    if not current.is_file():
        raise PolicyError("The package is empty: name at least one story to start it")
    home_result = backend.refresh_home(home, store, CHANNEL)
    report = backend.verify(home=home, channel=CHANNEL, deep=deep, client=client, cfg=cfg)
    if not report["healthy"]:
        raise PublishError("The package is incomplete; nothing was exported",
                           missing=[r["key"] for r in report["missing"]][:20], corrupted=[r["key"] for r in report["corrupted"]][:20],
                           unreadable=report["unreadable"][:20])  # fmt: skip
    inv = backend.inventory(home=home, client=client, cfg=cfg)
    inv.pop("_store")
    if not inv["complete"]:
        raise PublishError("Some indexes or releases could not be read; nothing was exported", unreadable=inv["unreadable"][:20])
    keys = sorted(r["key"] for r in inv["objects"] if r["referenced"])  # every object any listed index reaches
    for key in keys:
        check_key(key)
    payload = _payload(current.read_bytes(), home)
    sequence = payload["catalogSequence"]
    out = Path(out).expanduser().resolve() if out else exports_dir(home)
    folder = out / f"{NAME}-{sequence}"
    _clone_tree(root, folder, keys)
    archive = None
    if zip_:
        archive = out / f"{NAME}-{sequence}.zip"
        _zip(folder, keys, archive)
    total = sum((root / k).stat().st_size for k in keys)
    result = {"name": NAME, "sequence": sequence, "previous_sequence": before, "channel": CHANNEL, "folder": str(folder),
              "zip": str(archive) if archive else None, "zip_bytes": archive.stat().st_size if archive else None,
              "objects": len(keys), "bytes": total, "stories": [{"storyId": s["storyId"], "current": s["current"]} for s in payload["stories"]],
              "added": [r for r in receipts if not r.get("unchanged")], "unchanged": [r["story"] for r in receipts if r.get("unchanged")],
              "verified": {"objects": report["objects"], "deep": deep, "home_in_step": all(h.get("ok") for h in report["home"].values())},
              "home": {k: home_result.get(k) for k in ("sequence", "written", "error") if k in home_result}}  # fmt: skip
    _log(home, {"command": "export", "sequence": sequence, "previous": before, "folder": str(folder), "zip": result["zip"],
                "objects": len(keys), "added": [(r["story"], r["release"]) for r in result["added"]]})  # fmt: skip
    return result


def _clone_tree(src: Path, dst: Path, keys: list[str]) -> None:
    """Copy `keys` from `src` into a fresh `dst` (hard links where possible: every object is immutable or replaced
    atomically, never edited in place), staged and renamed so a half-written export never exists."""
    staged = dst.with_name(dst.name + ".tmp")
    shutil.rmtree(staged, ignore_errors=True)
    for key in keys:
        target = staged / key
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src / key, target)
        except OSError:
            shutil.copy2(src / key, target)
    shutil.rmtree(dst, ignore_errors=True)
    staged.rename(dst)


def _zip(folder: Path, keys: list[str], archive: Path) -> None:
    staged = archive.with_name(archive.name + ".tmp")
    with zipfile.ZipFile(staged, "w") as z:
        for key in keys:
            info = zipfile.ZipInfo(key, ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED if key.endswith(STORED) else zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, (folder / key).read_bytes())
    os.replace(staged, archive)

