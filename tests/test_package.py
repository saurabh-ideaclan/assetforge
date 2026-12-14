"""The FMS package (publish/package.py, doc 32): how stories reach the app. A whole signed tree per export,
catalogSequence rising across exports, FMS's path rules, a deterministic zip, the reference client syncing from the
exported folder, R2 writes refused as legacy, the CLI and the app routes. No network, no real SDK."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from typing import Any

import pytest

from assetforge.core.catalog import Library
from assetforge.errors import PolicyError
from assetforge.publish import backend, package
from assetforge.publish.client import Client
from assetforge.story import catalog_sign
from assetforge.story.project import StoryProject
from conftest import run_cli
from s3fake import CFG, FakeS3
from test_backend import SID, kite, rel, text_change  # noqa: F401 - fixture

pytestmark = pytest.mark.usefixtures("kite")


def folder_fetch(root: Path):  # noqa: ANN201
    """An anonymous GET over an exported folder, as FMS will serve it (ETag = MD5 of the body)."""

    def fetch(key: str, etag: str | None = None) -> tuple[int, bytes, str | None]:
        path = root / key
        if not path.is_file():
            return 404, b"", None
        body = path.read_bytes()
        tag = '"' + hashlib.md5(body).hexdigest() + '"'  # noqa: S324
        return (304, b"", tag) if etag == tag else (200, body, tag)

    return fetch


def client_for(home: Path, folder: Path, cache: Path) -> Client:
    return Client(folder_fetch(folder), catalog_sign.key_paths(home)[1].read_text().strip(), cache, channel="staging")


def files(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def test_exports_are_whole_trees_and_the_sequence_keeps_rising(home: Path, lib: Library, kite: StoryProject, tmp_path: Path) -> None:  # noqa: F811
    with pytest.raises(PolicyError, match="no package yet"):
        package.export(home=home, releases=[rel(kite, "r0001")], out=tmp_path / "out")
    first = package.export(home=home, releases=[rel(kite, "r0001")], out=tmp_path / "out", fresh=True)
    assert first["sequence"] == 1 and first["previous_sequence"] == 0 and first["added"][0]["release"] == "r0001"
    one = Path(first["folder"])
    assert one.name == "vn-catalog-1" and Path(first["zip"]).name == "vn-catalog-1.zip"
    keys = files(one)
    assert {k.split("/")[0] for k in keys} == set(package.ROOTS) and len(keys) == first["objects"]
    assert {"catalog/staging/current.json", "catalog/staging/home.json", "catalog/staging/history/1.json"} <= keys
    for key in keys:
        package.check_key(key)
    with zipfile.ZipFile(first["zip"]) as z:
        assert sorted(z.namelist()) == sorted(keys) and all(not n.startswith(("/", "_")) for n in z.namelist())
    # the exported folder is a complete channel by itself: verify finds every object, a client installs the story
    assert backend.verify(home=home, channel="staging", deep=True, client=package.LocalClient(one), cfg=package._cfg())["healthy"]
    client = client_for(home, one, tmp_path / "cache")
    assert client.sync()["new"] == [SID] and client.installed(SID)["release"] == "r0001"
    # a text change: the next export carries everything again (FMS versions whole trees), at the next sequence
    rid = text_change(lib, kite)
    second = package.export(home=home, releases=[rel(kite, rid)], out=tmp_path / "out")
    two = Path(second["folder"])
    assert second["sequence"] == 2 and second["previous_sequence"] == 1 and files(one) <= files(two)
    synced = client_for(home, two, tmp_path / "cache").sync()
    assert synced["changed"] == [SID] and "blobs" not in synced["downloaded"]  # a text change downloads no media
    # nothing new: the same sequence, the same bytes
    again = package.export(home=home, out=tmp_path / "again")
    assert again["sequence"] == 2 and again["added"] == []
    assert Path(again["zip"]).read_bytes() == Path(second["zip"]).read_bytes()
    # the R2 records were never touched by the package
    assert backend.read_log(home) == [] and backend.load_state(home)["channels"] == {}
    assert package.status(home)["last_export"]["sequence"] == 2


def test_a_base_tree_continues_the_sequence_fms_already_has(home: Path, lib: Library, kite: StoryProject, tmp_path: Path) -> None:  # noqa: F811
    s3 = FakeS3()  # a bucket that already reached sequence 2 (as staging had, before FMS)
    backend.publish(rel(kite, "r0001"), yes=True, home=home, client=s3, cfg=CFG)
    backend.set_listed(SID, listed=False, channel="staging", yes=True, home=home, client=s3, cfg=CFG)
    base = tmp_path / "base"
    for key, obj in s3.objects.items():
        (base / key).parent.mkdir(parents=True, exist_ok=True)
        (base / key).write_bytes(obj["body"])
    assert package.init(home, base)["sequence"] == 2
    with pytest.raises(PolicyError, match="already exists"):
        package.init(home, base)
    rid = text_change(lib, kite)
    result = package.export(home=home, releases=[rel(kite, rid)], out=tmp_path / "out")
    assert result["sequence"] == 3 and result["previous_sequence"] == 2


def test_a_base_signed_by_someone_else_is_refused(home: Path, kite: StoryProject, tmp_path: Path) -> None:  # noqa: F811
    package.export(home=home, releases=[rel(kite, "r0001")], out=tmp_path / "out", fresh=True)
    other = tmp_path / "other-home"
    tree = tmp_path / "out" / "vn-catalog-1"
    with pytest.raises(PolicyError, match="does not verify"):
        package.init(other, tree)  # another library makes its own key on first use
    assert not package.status(other)["exists"]


def test_package_paths_follow_fms_rules() -> None:
    for good in ("catalog/staging/current.json", "blobs/sha256/ab12.webp", "delivery/s/r0001/home.0123456789ab.json",
                 "stories/the-borrowed-name/releases/r0001/the_ninth_bell/locales/en.json"):  # fmt: skip
        package.check_key(good)
    for bad in ("_meta/x.json", "other/x.json", "blobs/a b.webp", "stories/../x", "/catalog/x", "blobs//x", "blobs/é.webp"):
        with pytest.raises(PolicyError):
            package.check_key(bad)


def test_writing_r2_directly_is_legacy(home: Path, kite: StoryProject, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.delenv("ASSETFORGE_R2_LEGACY_WRITES")
    s3 = FakeS3()
    with pytest.raises(PolicyError, match="legacy path"):
        backend.publish(rel(kite, "r0001"), yes=True, home=home, client=s3, cfg=CFG)
    assert s3.writes == 0
    assert package.export(home=home, releases=[rel(kite, "r0001")], out=tmp_path / "out", fresh=True)["sequence"] == 1
    monkeypatch.setenv("ASSETFORGE_R2_LEGACY_WRITES", "1")  # one command, on purpose
    assert backend.publish(rel(kite, "r0001"), yes=True, home=home, client=s3, cfg=CFG)["sequence"] == 1


def test_cli_export_and_package(home: Path, kite: StoryProject, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    code, out, _ = run_cli(capsys, "backend", "package", "--json")
    assert code == 0 and out["exists"] is False
    code, out, _ = run_cli(capsys, "backend", "export", str(kite.root), "--out", str(tmp_path / "out"), "--json")
    assert code == 7 and out["error"]["code"] == "POLICY_VIOLATION"
    code, out, _ = run_cli(capsys, "backend", "export", str(kite.root), "--fresh", "--out", str(tmp_path / "out"), "--json")
    assert code == 0 and out["sequence"] == 1 and Path(out["zip"]).is_file()
    code, out, _ = run_cli(capsys, "backend", "package", "--json")
    assert out["sequence"] == 1 and out["stories"] == [{"storyId": SID, "current": "r0001", "status": "live"}]
    code, out, _ = run_cli(capsys, "backend", "seed", "--out", str(tmp_path / "seed"), "--json")
    assert code == 0 and out["source"] == "package" and out["catalogSequence"] == 1


def test_app_routes_say_what_goes_in_then_export(home: Path, kite: StoryProject, tmp_path: Path) -> None:  # noqa: F811
    import threading

    from assetforge.app.api import router
    from assetforge.app.server import AppServer
    from test_ui_server import jcall

    srv = AppServer(home, router, token="secret")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        package.export(home=home, out=tmp_path / "first", releases=[rel(kite, "r0001")], fresh=True)
        _, view = jcall(srv, "/api/backend/package")
        assert view["exists"] and view["sequence"] == 1
        from assetforge.story.project import registered

        sid = next(iter(registered(home)))
        body: dict[str, Any] = {"stories": [sid], "out": str(tmp_path / "app")}
        _, planned = jcall(srv, "/api/backend/export", method="POST", body=body)
        assert planned["written"] is False and planned["adds"][0]["current"] == planned["adds"][0]["release"] == "r0001"
        _, done = jcall(srv, "/api/backend/export", method="POST", body={**body, "confirm": True})
        assert done["written"] and done["export"]["sequence"] == 1 and Path(done["export"]["zip"]).is_file()
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_pool()
