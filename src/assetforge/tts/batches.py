"""The narration ledger: page takes in provider batches, durable across crashes, restarts and expired batches.

An *item* is one page take, keyed by its fingerprint (model + voice + the page's request), with the absolute `target`
WAV it must end up as. A *batch* is one remote Batch API job; its `generation_jobs` row (kind `tts`) carries the
budget reservation and the final cost, so `budget` and `report` see narration spend like image spend.

Lifecycle (each step is crash-safe):
1. `enqueue`: items become `queued` unless the same key already has its file (then they cost nothing).
2. `submit`: in ONE transaction create the job + batch row (`submitting`, full key list) and mark the items
   `in_batch` (attempts + 1); reserve the estimate; write `input.jsonl`; only then call the provider.
   Creating a batch is not idempotent, so a crash between the call and saving its name is healed by `sync`, which
   *adopts* the remote batch whose display name is ours, and only gives up after `GRACE_SECONDS` with none found.
3. `sync`: poll; on success download the results file to `jobs/<job>/output.jsonl` *before* reading it (retention is
   undocumented), then ingest line by line (idempotent per key: temp file + rename, sha256), then reconcile: every
   key ends `succeeded`, or goes back to `queued` (missing, failed, implausible audio) until `MAX_ATTEMPTS`, then
   `failed`. A failed/expired/cancelled batch puts all its unfinished items back. Usage: one `usage_records` row.
4. `audit`: re-checks every batch's keys and every succeeded file's sha256. Read-only.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import time
import wave
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from assetforge.core import budget, db, pricing
from assetforge.core.util import dumps, loads, utcnow
from assetforge.errors import AssetForgeError, NotFoundError
from assetforge.tts import provider as providers
from assetforge.tts.voices import TOKENS_PER_SECOND

if TYPE_CHECKING:
    from assetforge.core.catalog import Library

MAX_ATTEMPTS = 3
GRACE_SECONDS = 600  # a `submitting` batch with no remote twin after this long never reached the provider
BATCH_DISCOUNT = 0.5  # the Batch API is half the standard price
ENDED = ("done", "failed")


def fingerprint(model: str, voice: str, request: dict[str, Any]) -> str:
    blob = json.dumps({"model": model, "voice": voice, "request": request}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def _age(stamp: str | None) -> float:
    if not stamp:
        return 0.0
    return time.time() - datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()


def _row(r: Any) -> dict[str, Any]:
    d = dict(r)
    for k in ("request", "keys", "error"):
        if k in d and isinstance(d[k], str):
            d[k] = loads(d[k], d[k])
    return d


# ---------------------------------------------------------------------- prices


def rates(lib: Library, model: str) -> dict[str, float]:
    return pricing.rates_for(lib, "gemini", model)[0]


def item_cost(lib: Library, model: str, tier: str, input_tokens: int, audio_tokens: int) -> float:
    r = rates(lib, model)
    usd = (input_tokens * r.get("input_text", 0) + audio_tokens * r.get("output_audio", 0)) / 1e6
    return round(usd * (BATCH_DISCOUNT if tier == "batch" else 1.0), 6)


def estimate(lib: Library, model: str, tier: str, words: Iterable[int]) -> float:
    """About 2.3 spoken words a second plus a breath per page; history refines this once it exists."""
    total = 0.0
    for w in words:
        seconds = 0.6 + w / 2.3
        total += item_cost(lib, model, tier, int(w * 1.4) + 4, int(seconds * TOKENS_PER_SECOND))
    return round(total * 1.2, 6)  # headroom: slow styles and pauses run long


# ---------------------------------------------------------------------- items


def enqueue(lib: Library, items: list[dict[str, Any]]) -> dict[str, list[str]]:
    """items: {key, book, page, voice, model, request, target, words}. Returns keys by outcome."""
    out: dict[str, list[str]] = {"queued": [], "done": [], "in_flight": []}
    now = utcnow()
    with db.transaction(lib.conn):
        for it in items:
            row = lib.conn.execute("SELECT status, target FROM tts_items WHERE key = ?", (it["key"],)).fetchone()
            if row and row["status"] == "succeeded" and Path(row["target"]).is_file():
                out["done"].append(it["key"])
                continue
            if row and row["status"] == "in_batch":
                out["in_flight"].append(it["key"])
                continue
            lib.conn.execute(
                "INSERT INTO tts_items (key, book, page, voice, model, request, target, words, status, attempts, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?) ON CONFLICT (key) DO UPDATE SET "
                "status = 'queued', target = excluded.target, error = NULL, attempts = 0, updated_at = excluded.updated_at",
                (it["key"], it["book"], int(it["page"]), it["voice"], it["model"], dumps(it["request"]), str(it["target"]),
                 int(it.get("words", 0)), now, now))  # fmt: skip
            out["queued"].append(it["key"])
    return out


def items(lib: Library, *, book: str | None = None, keys: Iterable[str] | None = None) -> list[dict[str, Any]]:
    sql, args = "SELECT * FROM tts_items WHERE 1 = 1", []
    if book:
        sql, args = sql + " AND book = ?", [*args, book]
    if keys is not None:
        keys = list(keys)
        sql, args = sql + f" AND key IN ({','.join('?' * len(keys))})", [*args, *keys]
    return [_row(r) for r in lib.conn.execute(sql + " ORDER BY book, page", args)]


def retry(lib: Library, *, book: str | None = None, keys: Iterable[str] | None = None) -> list[str]:
    """Failed items get a fresh set of attempts."""
    picked = [i["key"] for i in items(lib, book=book, keys=keys) if i["status"] == "failed"]
    with db.transaction(lib.conn):
        for k in picked:
            lib.conn.execute("UPDATE tts_items SET status = 'queued', attempts = 0, error = NULL, updated_at = ? WHERE key = ?",
                             (utcnow(), k))  # fmt: skip
    return picked


# ---------------------------------------------------------------------- submit


def submit(lib: Library, *, model: str, keys: Iterable[str] | None = None, project: str | None = None,
           max_cost: float | None = None) -> dict[str, Any] | None:
    """Send every queued item for `model` (or just `keys`) as one batch. Returns the batch, or None if nothing to do."""
    from assetforge.core import jobs

    queued = [i for i in items(lib, keys=keys) if i["status"] == "queued" and i["model"] == model]
    if not queued:
        return None
    prov = providers.get(lib.paths.home)
    est = estimate(lib, model, "batch", [i["words"] for i in queued])
    job_id = jobs.create_job(lib, "tts", {"tier": "batch", "keys": [i["key"] for i in queued]}, provider=prov.name, model=model)
    try:
        budget.reserve(lib, job_id, est, max_cost=max_cost)
    except AssetForgeError as exc:
        jobs.fail_job(lib, job_id, exc.to_dict())
        raise
    folder = lib.paths.jobs / job_id
    folder.mkdir(parents=True, exist_ok=True)
    display = f"af-tts-{job_id}-{hashlib.sha256(''.join(i['key'] for i in queued).encode()).hexdigest()[:8]}"
    now = utcnow()
    with db.transaction(lib.conn):  # write ahead: the ledger knows the batch before the provider does
        lib.conn.execute(
            "INSERT INTO tts_batches (job_id, provider, model, tier, display_name, phase, keys, dir, project, created_at) "
            "VALUES (?, ?, ?, 'batch', ?, 'submitting', ?, ?, ?, ?)",
            (job_id, prov.name, model, display, dumps([i["key"] for i in queued]), str(folder), project, now))
        for i in queued:
            lib.conn.execute("UPDATE tts_items SET status = 'in_batch', batch_id = ?, attempts = attempts + 1, "
                             "updated_at = ? WHERE key = ?", (job_id, now, i["key"]))  # fmt: skip
    jsonl = folder / "input.jsonl"
    tmp = jsonl.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps({"key": i["key"], "request": i["request"]}) + "\n" for i in queued))
    tmp.replace(jsonl)
    try:
        remote = prov.create_batch(model, jsonl, display)
    except AssetForgeError as exc:  # the provider refused: nothing was created remotely, so undo cleanly
        _end_batch(lib, job_id, error=exc.to_dict(), requeue=True)
        raise
    with db.transaction(lib.conn):
        lib.conn.execute("UPDATE tts_batches SET remote_name = ?, phase = 'submitted', submitted_at = ? WHERE job_id = ?",
                         (remote, utcnow(), job_id))  # fmt: skip
    return batch(lib, job_id)


def speak_now(lib: Library, key: str, *, project: str | None = None, max_cost: float | None = None) -> dict[str, Any]:
    """One item through the standard (non-batch) call: seconds, not hours, at twice the batch price."""
    from assetforge.core import jobs

    it = items(lib, keys=[key])
    if not it:
        raise NotFoundError(f"No narration item {key}")
    item = it[0]
    prov = providers.get(lib.paths.home)
    job_id = jobs.create_job(lib, "tts", {"tier": "standard", "keys": [key]}, provider=prov.name, model=item["model"])
    try:
        budget.reserve(lib, job_id, estimate(lib, item["model"], "standard", [item["words"]]), max_cost=max_cost)
    except AssetForgeError as exc:
        jobs.fail_job(lib, job_id, exc.to_dict())
        raise
    folder = lib.paths.jobs / job_id
    folder.mkdir(parents=True, exist_ok=True)
    now = utcnow()
    with db.transaction(lib.conn):
        lib.conn.execute(
            "INSERT INTO tts_batches (job_id, provider, model, tier, display_name, phase, keys, dir, project, created_at, "
            "submitted_at) VALUES (?, ?, ?, 'standard', ?, 'submitting', ?, ?, ?, ?, ?)",
            (job_id, prov.name, item["model"], f"af-tts-{job_id}", dumps([key]), str(folder), project, now, now))
        lib.conn.execute("UPDATE tts_items SET status = 'in_batch', batch_id = ?, attempts = attempts + 1, updated_at = ? "
                         "WHERE key = ?", (job_id, now, key))  # fmt: skip
    try:
        audio, usage = prov.speak(item["model"], item["request"])
    except AssetForgeError as exc:
        _end_batch(lib, job_id, error=exc.to_dict(), requeue=True)
        raise
    line = {"key": key, "response": {"candidates": [{"content": {"parts": [{"inlineData": {
        "mimeType": "audio/wav", "data": base64.b64encode(audio).decode()}}]}}], "usageMetadata": usage}}  # fmt: skip
    (folder / "output.jsonl").write_text(json.dumps(line) + "\n")  # same path as a batch: one ingest for both
    with db.transaction(lib.conn):
        lib.conn.execute("UPDATE tts_batches SET phase = 'downloaded', remote_state = 'succeeded' WHERE job_id = ?", (job_id,))
    _ingest(lib, batch(lib, job_id))
    return items(lib, keys=[key])[0]


# ---------------------------------------------------------------------- sync


def batch(lib: Library, job_id: str) -> dict[str, Any]:
    row = lib.conn.execute("SELECT * FROM tts_batches WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"No narration batch {job_id}")
    b = _row(row)
    counts = {r["status"]: r["n"] for r in lib.conn.execute(
        "SELECT status, count(*) AS n FROM tts_items WHERE batch_id = ? GROUP BY status", (job_id,))}  # fmt: skip
    job = lib.conn.execute("SELECT cost_usd, estimated_cost_usd FROM generation_jobs WHERE id = ?", (job_id,)).fetchone()
    return {**b, "counts": counts, "cost_usd": job["cost_usd"] if job else None,
            "estimate_usd": job["estimated_cost_usd"] if job else None}  # fmt: skip


def batches(lib: Library, *, open_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
    sql = "SELECT job_id FROM tts_batches" + (" WHERE phase NOT IN ('done', 'failed')" if open_only else "")
    return [batch(lib, r["job_id"]) for r in lib.conn.execute(sql + " ORDER BY created_at DESC LIMIT ?", (limit,))]


def sync(lib: Library) -> list[dict[str, Any]]:
    """Advance every open batch one step (adopt, poll, download, ingest). Safe to run anywhere, any time."""
    out = []
    for b in batches(lib, open_only=True, limit=1000):
        try:
            out.append(_advance(lib, b))
        except AssetForgeError as exc:  # a provider hiccup leaves the batch as it is; the next sync tries again
            out.append({**b, "sync_error": exc.to_dict()})
    return out


def _advance(lib: Library, b: dict[str, Any]) -> dict[str, Any]:
    job_id = b["job_id"]
    if b["phase"] == "submitting":
        remote = None
        if b["tier"] == "batch":
            remote = providers.get(lib.paths.home).find_batch(b["display_name"])
        if remote:
            with db.transaction(lib.conn):
                lib.conn.execute("UPDATE tts_batches SET remote_name = ?, phase = 'submitted', submitted_at = ? "
                                 "WHERE job_id = ? AND phase = 'submitting'", (remote, utcnow(), job_id))  # fmt: skip
            return batch(lib, job_id)
        if _age(b["created_at"]) > GRACE_SECONDS:
            _end_batch(lib, job_id, error={"code": "NEVER_SUBMITTED",
                                           "message": "The provider never received this batch; its pages are queued again"},
                       requeue=True)  # fmt: skip
        return batch(lib, job_id)
    if b["phase"] == "submitted":
        state, out_file, error = providers.get(lib.paths.home).batch_state(b["remote_name"])
        with db.transaction(lib.conn):
            lib.conn.execute("UPDATE tts_batches SET remote_state = ?, polled_at = ? WHERE job_id = ?", (state, utcnow(), job_id))
        if state in ("pending", "running"):
            return batch(lib, job_id)
        if state != "succeeded" or not out_file:
            _end_batch(lib, job_id, error={"code": f"BATCH_{state.upper()}", "message": error or f"Batch {state}"}, requeue=True)
            return batch(lib, job_id)
        raw = providers.get(lib.paths.home).download(out_file)
        dest = Path(b["dir"]) / "output.jsonl"
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(dest)  # the results are safe on disk before anything reads them
        with db.transaction(lib.conn):
            lib.conn.execute("UPDATE tts_batches SET phase = 'downloaded' WHERE job_id = ?", (job_id,))
        b = batch(lib, job_id)
    if b["phase"] == "downloaded":
        _ingest(lib, b)
    return batch(lib, job_id)


def _audio_check(seconds: float, words: int, pcm: bytes) -> str | None:
    if seconds < 0.3:
        return "no audio"
    if words and not 0.4 <= words / seconds <= 6.0:
        return f"implausible length: {words} words in {seconds:.1f} s"
    samples = memoryview(pcm).cast("h") if len(pcm) % 2 == 0 else memoryview(b"")
    if samples and max(abs(s) for s in samples[:: max(1, len(samples) // 4000)]) < 200:
        return "silent"
    return None


def _decode(data: bytes) -> tuple[bytes, float, bytes]:
    """The take as a WAV (Gemini sends RIFF; headerless 16-bit PCM is wrapped): (wav bytes, seconds, pcm)."""
    if data[:4] != b"RIFF":
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(data)
        data = buf.getvalue()
    with wave.open(io.BytesIO(data)) as w:
        return data, w.getnframes() / w.getframerate(), w.readframes(w.getnframes())


def _write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)


def _tokens(usage: dict[str, Any]) -> tuple[int, int]:
    get = lambda *names: next((int(usage[n]) for n in names if usage.get(n) is not None), 0)  # noqa: E731
    return get("promptTokenCount", "prompt_token_count"), get("candidatesTokenCount", "candidates_token_count")


def _ingest(lib: Library, b: dict[str, Any]) -> None:
    from assetforge.core import jobs

    job_id, tier, model = b["job_id"], b["tier"], b["model"]
    seen: dict[str, dict[str, Any] | None] = {}
    path = Path(b["dir"]) / "output.jsonl"
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.strip():
            row = json.loads(line)
            seen[row.get("key", "")] = row
    totals = {"input": 0, "audio": 0, "ms": 0, "cost": 0.0}
    voices = set()
    for it in items(lib, keys=b["keys"]):
        if it["status"] == "succeeded" and it["batch_id"] == job_id:  # already ingested (a re-run): just count it
            totals["input"] += it["input_tokens"]
            totals["audio"] += it["audio_tokens"]
            totals["ms"] += int((it["seconds"] or 0) * 1000)
            totals["cost"] += it["cost_usd"] or 0
            voices.add(it["voice"])
            continue
        if it["batch_id"] != job_id or it["status"] != "in_batch":
            continue  # moved on to another batch meanwhile
        row = seen.get(it["key"])
        problem, usage = None, {}
        if row is None:
            problem = {"code": "MISSING", "message": "The batch returned nothing for this page"}
        elif row.get("error") or not row.get("response"):
            problem = {"code": "PROVIDER_ERROR", "message": str(row.get("error") or "no response")}
        else:
            usage = row["response"].get("usageMetadata") or {}
            try:
                data = base64.b64decode(row["response"]["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
                wav, seconds, pcm = _decode(data)
                why = _audio_check(seconds, it["words"], pcm)
                if why:
                    problem = {"code": "BAD_AUDIO", "message": why}
                else:
                    _write(Path(it["target"]), wav)  # only a take that passed the checks reaches the book
            except (KeyError, IndexError, TypeError, ValueError, wave.Error, EOFError) as exc:
                problem = {"code": "BAD_RESPONSE", "message": f"{type(exc).__name__}: {exc}"}
        tin, taudio = _tokens(usage)
        cost = item_cost(lib, model, tier, tin, taudio) if usage else 0.0
        totals["input"] += tin
        totals["audio"] += taudio
        totals["cost"] += cost
        with db.transaction(lib.conn):
            if problem is None:
                sha = hashlib.sha256(Path(it["target"]).read_bytes()).hexdigest()
                lib.conn.execute(
                    "UPDATE tts_items SET status = 'succeeded', error = NULL, seconds = ?, input_tokens = ?, audio_tokens = ?, "
                    "cost_usd = ?, sha256 = ?, updated_at = ? WHERE key = ? AND batch_id = ?",
                    (round(seconds, 3), tin, taudio, cost, sha, utcnow(), it["key"], job_id))  # fmt: skip
                totals["ms"] += int(seconds * 1000)
                voices.add(it["voice"])
            else:
                status = "failed" if it["attempts"] >= MAX_ATTEMPTS else "queued"
                lib.conn.execute("UPDATE tts_items SET status = ?, error = ?, updated_at = ? WHERE key = ? AND batch_id = ?",
                                 (status, dumps(problem), utcnow(), it["key"], job_id))  # fmt: skip
    cost = round(totals["cost"], 6)
    raw = {"keys": len(b["keys"]), "returned": len(seen), "promptTokenCount": totals["input"],
           "candidatesTokenCount": totals["audio"]}  # fmt: skip
    r = rates(lib, model)
    with db.transaction(lib.conn):
        lib.conn.execute("DELETE FROM usage_records WHERE job_id = ?", (job_id,))  # re-ingest replaces, never doubles
        lib.conn.execute(
            "INSERT INTO usage_records (created_at, provider, model, operation, job_id, project, quality, size, images, "
            "input_text_tokens, output_audio_tokens, audio_ms, total_tokens, cost_usd, estimated_cost_usd, price_source, "
            "rates, raw_usage) VALUES (?, 'gemini', ?, 'tts', ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (utcnow(), model, job_id, b["project"], tier, ",".join(sorted(voices)) or None, totals["input"], totals["audio"],
             totals["ms"], totals["input"] + totals["audio"], cost, b.get("estimate_usd"),
             f"builtin{'-batch' if tier == 'batch' else ''}", dumps(r), dumps(raw)))  # fmt: skip
        lib.conn.execute("UPDATE tts_batches SET phase = 'done', ended_at = ? WHERE job_id = ?", (utcnow(), job_id))
    jobs.complete_job(lib, job_id, asset_id=None, result={"returned": len(seen), "keys": len(b["keys"])},  # type: ignore[arg-type]
                      cost_usd=cost)


def _end_batch(lib: Library, job_id: str, *, error: dict[str, Any], requeue: bool) -> None:
    """A batch that will never deliver: its unfinished items go back to the queue (or fail after MAX_ATTEMPTS)."""
    from assetforge.core import jobs

    with db.transaction(lib.conn):
        for it in lib.conn.execute("SELECT key, attempts FROM tts_items WHERE batch_id = ? AND status = 'in_batch'", (job_id,)):
            status = "queued" if requeue and it["attempts"] < MAX_ATTEMPTS else "failed"
            lib.conn.execute("UPDATE tts_items SET status = ?, error = ?, updated_at = ? WHERE key = ?",
                             (status, dumps(error), utcnow(), it["key"]))  # fmt: skip
        lib.conn.execute("UPDATE tts_batches SET phase = 'failed', ended_at = ?, error = ? WHERE job_id = ?",
                         (utcnow(), dumps(error), job_id))  # fmt: skip
    jobs.fail_job(lib, job_id, error)


def cancel(lib: Library, job_id: str) -> dict[str, Any]:
    b = batch(lib, job_id)
    if b["phase"] in ENDED:
        return b
    _end_batch(lib, job_id, error={"code": "CANCELLED", "message": "Cancelled here; a remote batch may still finish"},
               requeue=True)  # fmt: skip
    return batch(lib, job_id)


def watch(lib: Library, *, job_ids: Iterable[str] | None = None, sleep: Callable[[float], None] = time.sleep,
          on_poll: Callable[[list[dict[str, Any]]], None] | None = None, timeout: float = 48 * 3600) -> list[dict[str, Any]]:
    """Sync until the given (or all open) batches end. Polls fast at first, then every 5 minutes."""
    wanted = set(job_ids) if job_ids is not None else {b["job_id"] for b in batches(lib, open_only=True, limit=1000)}
    delay, started = 15.0, time.time()
    while True:
        sync(lib)
        state = [batch(lib, j) for j in wanted]
        if on_poll:
            on_poll(state)
        if all(b["phase"] in ENDED for b in state) or time.time() - started > timeout:
            return state
        sleep(delay)
        delay = min(delay * 1.5, 300.0)


# ---------------------------------------------------------------------- audit


def audit(lib: Library) -> dict[str, Any]:
    """Nothing lost: every key of every batch is accounted for, and every finished take is on disk, unchanged."""
    problems: list[dict[str, Any]] = []
    for b in batches(lib, limit=100000):
        known = {i["key"] for i in items(lib, keys=b["keys"])}
        for k in b["keys"]:
            if k not in known:
                problems.append({"batch": b["job_id"], "key": k, "problem": "item record missing"})
    for it in items(lib):
        if it["status"] != "succeeded":
            continue
        p = Path(it["target"])
        if not p.is_file():
            problems.append({"key": it["key"], "book": it["book"], "page": it["page"], "problem": "file missing"})
        elif it["sha256"] and hashlib.sha256(p.read_bytes()).hexdigest() != it["sha256"]:
            problems.append({"key": it["key"], "book": it["book"], "page": it["page"], "problem": "file changed"})
    counts = {r["status"]: r["n"] for r in lib.conn.execute("SELECT status, count(*) AS n FROM tts_items GROUP BY status")}
    return {"ok": not problems, "problems": problems, "items": counts,
            "open_batches": len(batches(lib, open_only=True, limit=1000))}  # fmt: skip
