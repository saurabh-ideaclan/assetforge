"""Narration: the script's checks, the AI draft and voice pick, and the batch ledger's durability with the offline fake
(crash after create → adopted, never resubmitted; expired batch and missing pages → queued again; re-ingest never
doubles; budget refuses; nothing lost), plus the CLI's no-silent-spend rule. No network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from assetforge.book import narration as N
from assetforge.book import steps
from assetforge.book.models import Source
from assetforge.book.project import register
from assetforge.core import settings_store
from assetforge.errors import BudgetExceededError, InvalidInputError
from assetforge.tts import batches
from assetforge.tts import provider as providers
from assetforge.tts import voices as V

from conftest import run_cli

BOOK = """# The Bee and the Elephant

## Page 1
"I am lost," said Little Bee.
"Can you please help me, Mr. Elephant?"

## Page 2
"Is this nest your home, Little Bee?" the elephant asked.

## Page 3
In the silence, one child began to laugh.
"""
CAST = """voices:
  - voice: Sulafat
    fits: [bedtime, gentle]
    base_style: "warm read-aloud"
  - voice: Umbriel
    fits: [comic]
"""


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> providers.FakeTTS:
    f = providers.FakeTTS(tmp_path / "remote")
    monkeypatch.setattr(providers, "OVERRIDE", f)
    return f


@pytest.fixture
def book(lib: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, str]:
    monkeypatch.setenv("ASSETFORGE_ENABLE_FAKE_PROVIDER", "1")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "book.md").write_text(BOOK)
    (tmp_path / "cast.yaml").write_text(CAST)
    V.register_cast(lib.paths.home, tmp_path / "cast.yaml")
    source = Source(title="The Bee and the Elephant", license="CC-BY-4.0", attribution="Room to Read, CC BY 4.0")
    project = steps.import_markdown(tmp_path / "bee", tmp_path / "src" / "book.md", source=source, provider="fake")
    return project, register(lib.paths.home, project)


def _draft(lib: Any, project: Any) -> N.Narration:
    return N.draft(steps.Ctx(lib, project, provider="fake"))


def test_draft_picks_a_locked_voice_and_keeps_the_words(lib: Any, book: Any) -> None:
    project, _ = book
    script = _draft(lib, project)
    assert script.voice == "Sulafat"  # the offline director picks the first locked voice
    assert [line.text for line in script.pages[0].lines] == ["The Bee and the Elephant"]  # page 0: the title, for the cover
    assert [line.text for line in script.pages[1].lines] == ['"I am lost," said Little Bee.',
                                                            '"Can you please help me, Mr. Elephant?"']
    assert N.check(project, script, lib.paths.home) == []


def test_a_script_made_before_titles_gets_the_title_read_plainly(lib: Any, book: Any) -> None:
    project, _ = book
    script = _draft(lib, project)
    old = script.model_dump(mode="json")
    old["pages"] = [p for p in old["pages"] if p["n"] != 0]
    N.path(project).write_text(json.dumps(old))
    loaded = N.load(project)
    assert loaded and loaded.pages[0].n == 0 and loaded.pages[0].lines[0].text == "The Bee and the Elephant"
    assert N.check(project, loaded, lib.paths.home) == []


def test_the_checker_refuses_changed_words_and_bad_tags(lib: Any, book: Any) -> None:
    project, _ = book
    script = _draft(lib, project)
    ok = script.model_copy(deep=True)
    ok.pages[3].lines[0].text = "In the silence, one child began to laugh. <giggle>"
    assert N.check(project, ok, lib.paths.home) == []  # a free tag where the text names the sound
    for bad, why in [("In the silence, one child began to LAUGH loudly.", "differ"),
                     ("In the silence, one child began to laugh. <scream>", "never"),
                     ("In the silence, one child began to laugh. <sob>", "approval"),
                     ("In the silence, one child began to laugh. [laughs]", "Square"),
                     ("<gasp> In the <sigh> silence, one <yawn> child began to laugh.", "at most")]:  # fmt: skip
        s = script.model_copy(deep=True)
        s.pages[3].lines[0].text = bad
        assert any(why in i["message"] for i in N.check(project, s, lib.paths.home)), bad
    s = script.model_copy(deep=True)
    s.voice = "Kore"  # a real voice, but not in the locked cast
    assert any("locked cast" in i["message"] for i in N.check(project, s, lib.paths.home))


def test_a_cleaned_draft_drops_unknown_tags_and_altered_lines() -> None:
    assert N._clean("Hello <laugh> there", "Hello there") == "Hello <laugh> there"
    assert N._clean("Hello <scream> there", "Hello there") == "Hello there"
    assert N._clean("Say warmly: Hello there", "Hello there") == "Hello there"  # a stage direction is not the text


def test_a_batch_makes_every_take_once_and_records_the_cost(lib: Any, book: Any, fake: providers.FakeTTS) -> None:
    project, bid = book
    _draft(lib, project)
    out = N.make(lib, project, bid)
    assert len(out["batch"]["keys"]) == 4 and out["batch"]["phase"] == "submitted"
    batches.sync(lib)
    pages = N.pages_status(lib, project, bid)
    assert [p["state"] for p in pages] == ["ready"] * 4
    assert all((project.root / p["audio"]).is_file() for p in pages)
    b = batches.batch(lib, out["batch"]["job_id"])
    assert b["phase"] == "done" and b["cost_usd"] > 0
    usage = lib.conn.execute("SELECT * FROM usage_records WHERE job_id = ?", (b["job_id"],)).fetchall()
    assert len(usage) == 1 and usage[0]["output_audio_tokens"] > 0 and usage[0]["operation"] == "tts"
    again = N.make(lib, project, bid)  # nothing left to pay for
    assert again["batch"] is None and len(again["done"]) == 4
    batches._ingest(lib, batches.batch(lib, b["job_id"]))  # re-ingesting never doubles the usage
    assert lib.conn.execute("SELECT count(*) FROM usage_records WHERE job_id = ?", (b["job_id"],)).fetchone()[0] == 1
    assert batches.audit(lib)["ok"]


def test_a_crash_after_create_is_adopted_not_resubmitted(lib: Any, book: Any, fake: providers.FakeTTS) -> None:
    project, bid = book
    _draft(lib, project)
    fake.crash_after_create = True
    with pytest.raises(KeyboardInterrupt):
        N.make(lib, project, bid)
    fake.crash_after_create = False
    [b] = batches.batches(lib, open_only=True)
    assert b["phase"] == "submitting" and b["remote_name"] is None
    batches.sync(lib)  # finds the remote batch by its display name
    assert batches.batch(lib, b["job_id"])["phase"] == "submitted"
    batches.sync(lib)
    assert len(fake.created) == 1  # paid once
    assert [p["state"] for p in N.pages_status(lib, project, bid)] == ["ready"] * 4


def test_a_batch_that_never_reached_the_provider_is_requeued_after_the_grace(lib: Any, book: Any, fake: providers.FakeTTS,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    project, bid = book
    _draft(lib, project)
    monkeypatch.setattr(fake, "create_batch", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        N.make(lib, project, bid)
    monkeypatch.setattr(batches, "GRACE_SECONDS", -1)
    batches.sync(lib)
    assert {p["state"] for p in N.pages_status(lib, project, bid)} == {"queued"}


def test_missing_and_failed_pages_go_back_to_the_queue_then_fail(lib: Any, book: Any, fake: providers.FakeTTS) -> None:
    project, bid = book
    _draft(lib, project)
    keys = [i["key"] for i in N.take_items(project, bid, N.require(project))]
    fake.drop, fake.fail = {keys[0]}, {keys[1]}
    for attempt in range(1, batches.MAX_ATTEMPTS + 1):
        batches.submit(lib, model=V.DEFAULT_MODEL) if attempt > 1 else N.make(lib, project, bid)
        batches.sync(lib)
        states = [p["state"] for p in N.pages_status(lib, project, bid)]
        assert states[2] == "ready"
        assert states[:2] == (["queued", "queued"] if attempt < batches.MAX_ATTEMPTS else ["failed", "failed"])
    assert batches.retry(lib, book=bid) == keys[:2]
    fake.drop = fake.fail = set()
    batches.submit(lib, model=V.DEFAULT_MODEL)
    batches.sync(lib)
    assert [p["state"] for p in N.pages_status(lib, project, bid)] == ["ready"] * 4


def test_an_expired_batch_puts_its_pages_back(lib: Any, book: Any, fake: providers.FakeTTS) -> None:
    project, bid = book
    _draft(lib, project)
    fake.end_state = "expired"
    out = N.make(lib, project, bid)
    batches.sync(lib)
    assert batches.batch(lib, out["batch"]["job_id"])["phase"] == "failed"
    assert {p["state"] for p in N.pages_status(lib, project, bid)} == {"queued"}
    assert lib.conn.execute("SELECT status FROM generation_jobs WHERE id = ?", (out["batch"]["job_id"],)).fetchone()[0] == "failed"


def test_the_budget_refuses_before_anything_is_sent(lib: Any, book: Any, fake: providers.FakeTTS) -> None:
    project, bid = book
    _draft(lib, project)
    settings_store.set_value(lib, "budget.per_request_usd", 0.0000001)
    with pytest.raises(BudgetExceededError):
        N.make(lib, project, bid)
    assert fake.created == []
    assert {p["state"] for p in N.pages_status(lib, project, bid)} == {"queued"}


def test_approve_a_take_and_a_new_voice_keeps_it(lib: Any, book: Any, fake: providers.FakeTTS) -> None:
    project, bid = book
    _draft(lib, project)
    with pytest.raises(InvalidInputError):
        N.approve(lib, project, bid, 1)  # nothing made yet
    N.make(lib, project, bid, now=True)
    N.approve(lib, project, bid, 1)
    book_ = steps.assemble(steps.Ctx(lib, project))
    assert book_.pages[0].narration and (project.root / book_.pages[0].narration).is_file()
    assert book_.title_narration is None  # the title is approved on its own
    N.approve(lib, project, bid, 0)
    book_ = steps.assemble(steps.Ctx(lib, project))
    assert book_.title_narration and (project.root / book_.title_narration).is_file()
    N.set_voice(project, "Umbriel", lib.paths.home)
    pages = N.pages_status(lib, project, bid)
    assert pages[1]["state"] == "draft" and pages[1]["approved"]  # page 1: the approved Sulafat take stays
    with pytest.raises(InvalidInputError):
        N.set_voice(project, "Kore", lib.paths.home)  # not locked


def test_a_person_edit_survives_a_new_draft(lib: Any, book: Any) -> None:
    project, _ = book
    script = _draft(lib, project).model_dump(mode="json")
    script["pages"][1]["lines"][0]["style"] = "Mr. Elephant: deep and slow"
    N.save_edit(project, script, lib.paths.home)
    again = N.draft(steps.Ctx(lib, project, provider="fake", fresh=True))
    assert again.pages[1].lines[0].style == "Mr. Elephant: deep and slow"
    bad = again.model_dump(mode="json")
    bad["pages"][0]["lines"][0]["text"] = "Hello"
    with pytest.raises(InvalidInputError):
        N.save_edit(project, bad, lib.paths.home)


def test_prices_follow_the_announced_change(lib: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from assetforge.core import pricing

    monkeypatch.setattr(pricing, "utcnow", lambda: "2026-12-20T00:00:00Z")
    assert batches.item_cost(lib, V.DEFAULT_MODEL, "batch", 0, 1_000_000) == 4.5
    monkeypatch.setattr(pricing, "utcnow", lambda: "2027-01-02T00:00:00Z")
    assert batches.item_cost(lib, V.DEFAULT_MODEL, "batch", 0, 1_000_000) == 9.0


def test_the_cli_never_spends_without_yes(lib: Any, book: Any, fake: providers.FakeTTS, capsys: Any) -> None:
    project, _ = book
    _draft(lib, project)
    code, out, _ = run_cli(capsys, "tts", "submit", "--dir", str(project.root), "--json")
    assert code == 7 and fake.created == []
    code, out, _ = run_cli(capsys, "tts", "submit", "--dir", str(project.root), "--yes", "--json")
    assert code == 0 and out["batch"]["job_id"]
    code, out, _ = run_cli(capsys, "tts", "sync", "--json")
    code, out, _ = run_cli(capsys, "tts", "audit", "--json")
    assert code == 0 and out["ok"] and out["items"] == {"succeeded": 4}
    code, out, _ = run_cli(capsys, "tts", "script", "--dir", str(project.root), "--json")
    assert [p["state"] for p in out["pages"]] == ["ready"] * 4
    assert json.loads((project.root / N.FILE).read_text())["voice"] == "Sulafat"


def test_the_app_drafts_makes_and_approves_narration(home: Path, book: Any, fake: providers.FakeTTS,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    import threading
    import time

    from assetforge.app.api import router
    from assetforge.app.server import AppServer
    from test_ui_server import call, jcall

    project, bid = book
    monkeypatch.setattr(batches.time, "sleep", lambda s: None)
    srv = AppServer(home, router, token="secret")
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        def task(stage: str, **extra: Any) -> dict[str, Any]:
            status, started = jcall(srv, f"/api/books/{bid}/run", method="POST", body={"stage": stage, **extra})
            assert status == 200, started
            for _ in range(600):
                _, data = jcall(srv, f"/api/tasks/{started['task_id']}")
                if data["task"]["state"] not in ("queued", "running"):
                    return data["task"]
                time.sleep(0.05)
            raise AssertionError("task did not finish")

        _, nar = jcall(srv, f"/api/books/{bid}/narration")
        assert nar["script"] is None and nar["cast"][0]["voice"] == "Sulafat"
        assert task("narrate")["state"] == "succeeded"
        assert task("speak")["state"] == "succeeded"
        for _ in range(200):  # the watcher task fetches the batch
            _, nar = jcall(srv, f"/api/books/{bid}/narration")
            if nar["counts"].get("ready") == 4:
                break
            time.sleep(0.05)
        assert nar["counts"] == {"ready": 4}
        status, _, body = call(srv, f"/book-media/{bid}/{nar['pages'][0]['audio']}")
        assert status == 200 and body[:4] == b"RIFF"
        assert call(srv, f"/book-media/{bid}/narration.json")[0] == 404  # only images and takes are served
        status, nar = jcall(srv, f"/api/books/{bid}/narration/approve", method="POST", body={"page": 1})
        assert status == 200 and nar["pages"][1]["state"] == "approved"
        status, err = jcall(srv, f"/api/books/{bid}/narration/voice", method="POST", body={"voice": "Kore"})
        assert status == 400
        status, aud = jcall(srv, f"/api/books/{bid}/narration/audition", method="POST", body={"page": 1, "voices": ["Umbriel"]})
        assert status == 200 and aud["sent"] == 1
        assert jcall(srv, f"/api/books/{bid}/narration/audition", method="POST", body={"page": 1, "voices": ["Kore"]})[0] == 400
        _, aud = jcall(srv, f"/api/books/{bid}/narration/auditions?page=1")
        assert [t["voice"] for t in aud["takes"]] == ["Sulafat", "Umbriel"]
        status, voices = jcall(srv, "/api/voices")
        assert status == 200 and voices["cast"][0]["voice"] == "Sulafat" and voices["samples"] == []
        assert call(srv, "/api/voices/sample/Sulafat")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_pool()


def test_an_audition_reads_one_page_in_each_locked_voice(lib: Any, book: Any, fake: providers.FakeTTS) -> None:
    project, bid = book
    before = N.auditions(lib, project, bid, page=2)
    assert [t["voice"] for t in before["takes"]] == ["Sulafat", "Umbriel"]  # works before any script is drafted
    assert {t["state"] for t in before["takes"]} == {"none"} and before["each_usd"] > 0
    N.audition(lib, project, bid, page=2, voices=["Umbriel"])
    assert {t["voice"]: t["state"] for t in N.auditions(lib, project, bid, page=2)["takes"]}["Umbriel"] == "in_batch"
    batches.sync(lib)
    takes = {t["voice"]: t for t in N.auditions(lib, project, bid, page=2)["takes"]}
    assert takes["Umbriel"]["state"] == "ready" and (project.root / takes["Umbriel"]["audio"]).is_file()
    assert takes["Sulafat"]["state"] == "none"
    assert N.auditions(lib, project, bid, page=99)["takes"] == []  # no such page


def test_voice_samples_come_from_the_cast_files_folder(lib: Any, tmp_path: Path) -> None:
    (tmp_path / "clips").mkdir()
    (tmp_path / "clips" / "batch__bee-p01__Sulafat.wav").write_bytes(b"RIFF")
    (tmp_path / "cast.yaml").write_text("samples: clips\n" + CAST)
    V.register_cast(lib.paths.home, tmp_path / "cast.yaml")
    assert V.sample(lib.paths.home, "sulafat") == (tmp_path / "clips" / "batch__bee-p01__Sulafat.wav").resolve()
    assert V.sample(lib.paths.home, "Umbriel") is None
