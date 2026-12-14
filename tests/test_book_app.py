"""Picture books in the desktop app, through the HTTP API with the offline provider: create, run stages as tasks,
a person's correction setting later stages aside, invalid edits refused, the book's own images only."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from assetforge.app.api import router
from assetforge.app.server import AppServer

from test_ui_server import call, jcall


@pytest.fixture
def server(home: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ASSETFORGE_ENABLE_FAKE_PROVIDER", "1")
    srv = AppServer(home, router, token="secret")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    srv.close_pool()


def run(srv: AppServer, bid: str, stage: str) -> dict[str, Any]:
    status, started = jcall(srv, f"/api/books/{bid}/run", method="POST", body={"stage": stage})
    assert status == 200, started
    deadline = time.time() + 60
    while time.time() < deadline:
        _, data = jcall(srv, f"/api/tasks/{started['task_id']}")
        if data["task"]["state"] not in ("queued", "running"):
            return data["task"]
        time.sleep(0.1)
    raise AssertionError("task did not finish")


def test_book_flow_with_human_corrections(server: AppServer, home: Path) -> None:
    status, made = jcall(server, "/api/books", method="POST", body={"title": "Kiko and the Kite", "idea": "A windy hill",
                                                                     "pages": 4, "provider": "fake"})  # fmt: skip
    assert status == 200 and made["id"] == "kiko-and-the-kite" and made["book"]["style"] == "FW-01"
    bid = made["id"]
    assert jcall(server, "/api/books")[1]["books"][0]["id"] == bid
    assert run(server, bid, "concept")["state"] == "succeeded"
    task = run(server, bid, "make")
    assert task["state"] == "succeeded" and task["result"]["assembled"] and task["kind"] == "book.make"
    _, d = jcall(server, f"/api/books/{bid}")
    assert d["progress"]["next"] == "art" and len(d["pages"]["pages"]) == 4 and d["check"]["errors"] == 0
    assert {t["kind"] for t in d["tasks"]} == {"book.concept", "book.make"}

    # a person corrects the concept: the stages built on the old one are set aside, and their check goes with them
    concept = {**d["concept"], "heart": "Friends make windy days better."}
    _, saved = jcall(server, f"/api/books/{bid}/save", method="POST", body={"part": "concept", "data": concept})
    assert saved["changed"] and saved["set_aside"] == ["cast", "plan", "pages", "briefs", "assembled"]
    _, d = jcall(server, f"/api/books/{bid}")
    assert d["concept"]["heart"] == "Friends make windy days better." and d["progress"]["next"] == "cast" and d["check"] is None
    _, again = jcall(server, f"/api/books/{bid}/save", method="POST", body={"part": "concept", "data": concept})
    assert again["changed"] is False and again["set_aside"] == []

    # a correction to the words keeps the earlier stages and re-checks
    assert run(server, bid, "make")["state"] == "succeeded"
    _, d = jcall(server, f"/api/books/{bid}")
    pages = d["pages"]
    pages["pages"][0]["text"] = ["One", "two"]
    _, saved = jcall(server, f"/api/books/{bid}/save", method="POST", body={"part": "pages", "data": pages})
    assert saved["set_aside"] == [] and saved["check"]["errors"] == 0  # re-assembled at once

    status, bad = jcall(server, f"/api/books/{bid}/save", method="POST", body={"part": "cast", "data": {"characters": "x"}})
    assert status == 400 and "not valid" in bad["error"]["message"]
    status, bad = jcall(server, f"/api/books/{bid}/run", method="POST", body={"stage": "publish"})
    assert status == 400

    # art and tap spots as tasks, then the child's reader and its data
    _, started = jcall(server, f"/api/books/{bid}/run", method="POST", body={"stage": "art", "image_provider": "fake"})
    deadline = time.time() + 60
    while time.time() < deadline:
        task = jcall(server, f"/api/tasks/{started['task_id']}")[1]["task"]
        if task["state"] not in ("queued", "running"):
            break
        time.sleep(0.1)
    assert task["state"] == "succeeded" and task["result"]["painted"] == 4, task
    assert run(server, bid, "spots")["state"] == "succeeded"
    _, d = jcall(server, f"/api/books/{bid}")
    assert d["progress"]["next"] is None and d["cover"] == f"/book-media/{bid}/images/p01.png"
    assert call(server, d["cover"])[0] == 200
    status, _, html = call(server, "/static/reader.html")
    assert status == 200 and b"reader.js" in html and call(server, "/static/reader.js")[0] == 200


def test_book_media_serves_only_its_images(server: AppServer, home: Path, tmp_path: Path) -> None:
    from assetforge.book import steps
    from assetforge.book.models import Source
    from assetforge.book.project import register

    src = tmp_path / "src"
    (src / "img").mkdir(parents=True)
    (src / "img" / "a.jpg").write_bytes(b"\xff\xd8jpeg")
    (src / "book.md").write_text("# Rain\n\n## Page 1\n![](img/a.jpg)\nIt rained.\n")
    project = steps.import_markdown(home / "books" / "rain", src / "book.md",
                                    source=Source(title="Rain", license="CC-BY-4.0", attribution="By A"))  # fmt: skip
    bid = register(home, project)
    status, _, body = call(server, f"/book-media/{bid}/images/a.jpg")
    assert status == 200 and body == b"\xff\xd8jpeg"
    assert call(server, f"/book-media/{bid}/book.json")[0] == 404
    assert call(server, f"/book-media/{bid}/images/../book.json")[0] == 404
    _, d = jcall(server, "/api/books")
    assert d["books"][0]["cover"] == f"/book-media/{bid}/images/a.jpg" and d["books"][0]["imported"] is True
