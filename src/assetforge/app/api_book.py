"""Picture-book endpoints for the desktop app: list and create books, run each writing stage as a durable task you can
watch, and save a person's corrections to any stage (human in the loop).

- `GET /api/books`, `POST /api/books` (create in `<library>/books/<slug>`).
- `GET /api/books/{id}`: config, stage progress, every stage's content, the last check, the book's tasks.
- `POST /api/books/{id}/run` `{stage}`: concept|cast|plan|write|brief|assemble|make|check, art `{pages?, redo?}`
  (paints pages: paid image calls) and spots `{redo?}` (a vision model places the tap targets), as a task (`book.<stage>`;
  one at a time per book: they all share the `text` lock). Every model call is a cached text job, so nothing is lost.
- `POST /api/books/{id}/save` `{part, data}`: a person's edit of concept|cast|plan|pages, validated by the models. A
  changed stage sets aside the stages after it, exactly as when the writer changes it (`book/steps._save_stage`).
- `POST /api/books/{id}/settings`: idea, age, page count, word limit (the title and style stay as made).
- `GET /book-media/{id}/{path}`: the book's own images (imported art) and nothing else.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import time
from pathlib import Path
from typing import Any

from assetforge.app.server import FileResponse, Request, Router
from assetforge.book import narration, steps, styles
from assetforge.book.project import FILES, BookProject, register, registered
from assetforge.core.catalog import Library
from assetforge.core.util import slugify
from assetforge.errors import AssetForgeError, InternalError, InvalidInputError, NotFoundError

RUNS = {"concept": steps.concept, "cast": steps.cast, "plan": steps.plan, "write": steps.write, "brief": steps.brief,
        "taps": steps.taps, "assemble": steps.assemble}  # fmt: skip
STAGES = (*RUNS, "make", "check", "art", "spots", "narrate", "speak")
TITLES = {"concept": "Write the concept", "cast": "Create the cast", "plan": "Plan the pages", "write": "Write the words",
          "brief": "Write the illustration briefs", "assemble": "Assemble the book", "make": "Run every writing stage",
          "check": "Check the book", "art": "Paint the pages", "spots": "Place the tap spots", "taps": "Plan the story taps",
          "narrate": "Draft the narration script", "speak": "Make the narration"}  # fmt: skip
EDITABLE = ("concept", "cast", "plan", "pages")
_lock = threading.Lock()


def _book(lib: Library, bid: str) -> BookProject:
    root = registered(lib.paths.home).get(bid)
    if root is None:
        raise NotFoundError(f"No book {bid!r}")
    return BookProject(root)


def _read(project: BookProject, part: str) -> Any:
    return project.load(part).model_dump(mode="json") if project.has(part) else None


def _summary(lib: Library, bid: str, project: BookProject) -> dict[str, Any]:
    config = project.config
    st = steps.status(project)
    lint = _lint(project)
    cover = None
    cover_file = project.root / "cover.txt"
    if cover_file.exists() and cover_file.read_text().strip():
        cover = f"/book-media/{bid}/{cover_file.read_text().strip()}"
    pages = project.load("pages").pages if project.has("pages") else []  # type: ignore[attr-defined]
    if cover is None and pages and pages[0].image:
        cover = f"/book-media/{bid}/{pages[0].image}"
    return {"id": bid, "title": config.title, "idea": config.idea, "age": config.age, "style": config.style,
            "imported": config.keeps_art, "new_art": config.new_art, "pages": config.pages, "written_pages": len(pages), "progress": st,
            "lint": {"errors": lint["errors"], "warnings": lint["warnings"]} if lint else None, "cover": cover,
            "dir": str(project.root),
            "updated": max((p.stat().st_mtime for p in project.root.glob("*.json")), default=0)}  # fmt: skip


def _lint(project: BookProject) -> dict[str, Any] | None:
    """The last check, only while the pages it checked still exist (a set-aside stage takes its check with it)."""
    path = project.root / "lint.json"
    if not project.has("pages"):
        return None
    try:
        return json.loads(path.read_text()) if path.exists() else None
    except ValueError:
        return None


def _tasks(lib: Library, bid: str) -> list[dict[str, Any]]:
    from assetforge.core import tasks

    return tasks.list_tasks(lib, story=f"book:{bid}", limit=12, full=True)


def start_book_task(home: Path, lib: Library, bid: str, body: dict[str, Any]) -> dict[str, Any]:
    from assetforge.core import tasks

    project = _book(lib, bid)
    stage = str(body.get("stage"))
    with _lock:
        probe = {"id": "", "story": f"book:{bid}", "locks": ["text"], "created_at": time.time() + 1}
        blockers = tasks.conflicting(lib, probe)
        task = tasks.create(home, f"book.{stage}", title=f"{TITLES[stage]} — {project.config.title}", story=f"book:{bid}",
                            project=project.config.asset_project, started_by="app", request=body, locks=("text",),
                            cancellable=False, retryable=True, result_link=f"#/book/{bid}", queued=bool(blockers))  # fmt: skip
    threading.Thread(target=_work, args=(home, project.root, task, body), daemon=True, name=f"book-{stage}").start()
    out: dict[str, Any] = {"task_id": task.id, "queued": bool(blockers)}
    if blockers:
        out["waiting_for"] = blockers[0]["title"]
    return out


def _work(home: Path, root: Path, task: Any, body: dict[str, Any]) -> None:
    from assetforge.errors import ProviderError

    stage = str(body["stage"])
    try:
        task.wait_turn()
        task.step(TITLES[stage])
        with Library(home) as lib:
            project = BookProject(root)
            ctx = steps.Ctx(lib=lib, project=project, provider=body.get("provider") or None,
                            model=body.get("model") or None, fresh=bool(body.get("fresh")))  # fmt: skip
            if stage == "make":
                result: Any = steps.run(ctx)
            elif stage in ("art", "spots"):
                from assetforge.book import art

                pages = [int(n) for n in body.get("pages") or []]
                result = (art.paint(ctx, pages=pages or None, redo=bool(body.get("redo")),
                                    image_provider=str(body.get("image_provider") or "auto")) if stage == "art"
                          else art.spots(ctx, redo=bool(body.get("redo"))))  # fmt: skip
                steps.assemble(ctx)
                result["check"] = steps.check(project)
            elif stage == "check":
                result = steps.check(project)
            elif stage == "narrate":
                result = {"script": narration.draft(ctx).model_dump(mode="json")}
            elif stage == "speak":  # paid: the page asked first and showed the estimate
                pages = [int(n) for n in body.get("pages") or []]
                result = narration.make(lib, project, _bid_of(home, root), pages=pages or None, now=bool(body.get("now")))
                if result.get("batch"):
                    watch_narration(home)
            else:
                RUNS[stage](ctx)
                result = {"stage": stage, "progress": steps.status(project)}
                if stage == "assemble":
                    result["check"] = steps.check(project)
            task.succeed(result, calls=list(ctx.calls))
    except ProviderError as exc:
        if exc.details.get("kind") == "needs_confirmation":
            task.wait_for_you("A paid fallback is waiting for your yes", error=exc.to_dict())
        else:
            task.fail(exc.to_dict())
    except AssetForgeError as exc:
        task.fail(exc.to_dict())
    except Exception as exc:  # noqa: BLE001 - reported to the UI
        task.fail(InternalError(f"{type(exc).__name__}: {exc}").to_dict())
    finally:
        if not task.ended:
            task.succeed()
        task.close()


def _bid_of(home: Path, root: Path) -> str:
    return next(bid for bid, r in registered(home).items() if Path(r).resolve() == Path(root).resolve())


_watch_lock = threading.Lock()
_watching: set[str] = set()


def watch_narration(home: Path) -> None:
    """One watcher per library: a task that polls open narration batches until they end, then saves the takes.
    Started after a submit and when the app starts with batches still open (nothing waits on a closed app)."""
    from assetforge.core import tasks
    from assetforge.tts import batches

    key = str(home)
    with _watch_lock:
        if key in _watching:
            return
        _watching.add(key)

    def loop() -> None:
        try:
            with Library(home) as lib:
                pending = batches.batches(lib, open_only=True, limit=1000)
                if not pending:
                    return
                with tasks.track(home, "tts.watch", title=f"Narration: waiting for {len(pending)} batch(es)",
                                 started_by="app", result_link="#/book") as task:  # fmt: skip
                    task.step("Waiting for Google (usually minutes, at most 24 h)")
                    seen: dict[str, str] = {}

                    def report(state: list[dict[str, Any]]) -> None:
                        for b in state:
                            mark = f"{b['phase']}/{b.get('remote_state') or ''}"
                            if seen.get(b["job_id"]) != mark:
                                seen[b["job_id"]] = mark
                                task.log(f"{b['job_id']}: {mark} {b['counts']}")

                    final = batches.watch(lib, on_poll=report)
                    task.succeed({"batches": [{"job_id": b["job_id"], "phase": b["phase"], "counts": b["counts"],
                                               "cost_usd": b["cost_usd"]} for b in final]})  # fmt: skip
        except Exception:  # noqa: BLE001 - the next app start or `tts sync` picks the batches up again
            pass
        finally:
            with _watch_lock:
                _watching.discard(key)

    threading.Thread(target=loop, daemon=True, name="tts-watch").start()


def register_routes(router: Router) -> None:
    @router.route("GET", "/api/books")
    def list_books(req: Request, lib: Library) -> dict[str, Any]:
        items, unreadable = [], []
        for bid, root in sorted(registered(lib.paths.home).items()):
            try:
                items.append(_summary(lib, bid, BookProject(root)))
            except (AssetForgeError, ValueError, OSError) as exc:
                unreadable.append({"id": bid, "dir": str(root), "error": str(exc).splitlines()[0][:200]})
        items.sort(key=lambda b: -b["updated"])
        return {"books": items, "unreadable": unreadable, "default_dir": str(lib.paths.home / "books"),
                "styles": [{"id": s.id, "name": s.name, "enabled": s.enabled} for s in styles.STYLES.values()]}  # fmt: skip

    @router.route("POST", "/api/books")
    def create_book(req: Request, lib: Library) -> dict[str, Any]:
        body = dict(req.body or {})
        title = str(body.get("title") or "").strip()
        if not title:
            raise InvalidInputError("Give the book a title")
        root = lib.paths.home / "books" / slugify(title)
        options = {k: body[k] for k in ("idea", "age", "pages", "words_per_page", "provider", "model", "style") if body.get(k)}
        project = steps.init(root, title=title, **options)
        bid = register(lib.paths.home, project)
        return {"id": bid, "book": _summary(lib, bid, project)}

    @router.route("GET", r"/api/books/(?P<bid>[a-z0-9-]+)")
    def book_detail(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        project = _book(lib, bid)
        return {**_summary(lib, bid, project), "config": project.config.model_dump(mode="json"),
                **{part: _read(project, part) for part in ("concept", "cast", "plan", "pages")},
                "check": _lint(project), "tasks": _tasks(lib, bid)}  # fmt: skip

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/run")
    def run_book(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        body = dict(req.body or {})
        if body.get("stage") not in STAGES:
            raise InvalidInputError(f"stage must be one of {STAGES}")
        return start_book_task(req.server.home, lib, bid, body)

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/save")
    def save_book(req: Request, lib: Library) -> dict[str, Any]:
        """A person's correction to one stage. Later stages built from the old version are set aside."""
        bid = req.match["bid"]
        project = _book(lib, bid)
        body = dict(req.body or {})
        part = body.get("part")
        if part not in EDITABLE:
            raise InvalidInputError(f"part must be one of {EDITABLE}")
        model = FILES[part][1]
        try:
            value = model.model_validate(body.get("data"))
        except ValueError as exc:
            raise InvalidInputError(f"That {part} is not valid: {exc}") from exc
        ctx = steps.Ctx(lib=lib, project=project)
        before = {s["stage"]: s["done"] for s in steps.status(project)["stages"]}
        changed = steps._save_stage(ctx, part, value)
        if part == "pages" and before.get("assembled"):
            steps.assemble(ctx)  # words, tap spots or text corners only: assembling again needs no model call
        after = {s["stage"]: s["done"] for s in steps.status(project)["stages"]}
        stale = [s for s, done in before.items() if done and not after.get(s)]
        report = steps.check(project) if project.has("pages") else None
        return {"changed": changed, "set_aside": stale, "check": report}

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/settings")
    def book_settings(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        project = _book(lib, bid)
        body = dict(req.body or {})
        allowed = {k: body[k] for k in ("idea", "age", "pages", "words_per_page", "provider", "model") if k in body}
        config = project.config.model_copy(update=allowed)
        project.save("config", type(project.config).model_validate(config.model_dump()))
        return {"config": project.config.model_dump(mode="json")}

    @router.route("GET", "/api/voices")
    def voices(req: Request, lib: Library) -> dict[str, Any]:
        """The voice tool on its own: the locked cast and every voice the provider offers."""
        from assetforge.tts import voices as V

        return {"cast": V.cast(lib.paths.home), "cast_file": str(V.cast_file(lib.paths.home) or ""),
                "voices": V.VOICES, "model": V.DEFAULT_MODEL,
                "samples": [v for v in V.VOICES if V.sample(lib.paths.home, v)]}  # fmt: skip

    @router.route("GET", r"/api/voices/sample/(?P<voice>[A-Za-z]+)")
    def voice_sample(req: Request, lib: Library) -> Any:
        from assetforge.tts import voices as V

        path = V.sample(lib.paths.home, req.match["voice"])
        if not path:
            raise NotFoundError("No audition clip for this voice", hint="Add `samples: <folder>` to the voice cast file")
        return FileResponse(path, mimetypes.guess_type(path.name)[0], cache="max-age=3600")

    @router.route("GET", r"/api/books/(?P<bid>[a-z0-9-]+)/narration/auditions")
    def narration_auditions(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        return narration.auditions(lib, _book(lib, bid), bid, page=int((req.query.get("page") or ["1"])[0]))

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/narration/audition")
    def narration_audition(req: Request, lib: Library) -> dict[str, Any]:
        """Paid (a few tenths of a cent a voice): the page asked first and showed the price."""
        from assetforge.tts import voices as V

        bid = req.match["bid"]
        project = _book(lib, bid)
        body = dict(req.body or {})
        names = [V.require_in_cast(lib.paths.home, str(v))["voice"] for v in body.get("voices") or []]
        if not names:
            raise InvalidInputError("Pick at least one locked voice")
        page = int(body.get("page", 1))  # 0 is the title
        out = narration.audition(lib, project, bid, page=page, voices=names)
        if out.get("batch"):
            watch_narration(req.server.home)
        return {**narration.auditions(lib, project, bid, page=page), "sent": len(out["queued"])}

    @router.route("GET", r"/api/books/(?P<bid>[a-z0-9-]+)/narration")
    def narration_detail(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        return narration.summary(lib, _book(lib, bid), bid)

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/narration/save")
    def narration_save(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        project = _book(lib, bid)
        narration.save_edit(project, dict((req.body or {}).get("script") or {}), lib.paths.home)
        return narration.summary(lib, project, bid)

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/narration/voice")
    def narration_voice(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        project = _book(lib, bid)
        narration.set_voice(project, str((req.body or {}).get("voice") or ""), lib.paths.home)
        return narration.summary(lib, project, bid)

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/narration/approve")
    def narration_approve(req: Request, lib: Library) -> dict[str, Any]:
        bid = req.match["bid"]
        project = _book(lib, bid)
        body = dict(req.body or {})
        narration.approve(lib, project, bid, int(body.get("page") or 0), approved=body.get("approved", True) is not False)
        if project.has("assembled"):
            steps.assemble(steps.Ctx(lib=lib, project=project))  # the reader plays approved takes only
        return narration.summary(lib, project, bid)

    @router.route("POST", r"/api/books/(?P<bid>[a-z0-9-]+)/narration/sync")
    def narration_sync(req: Request, lib: Library) -> dict[str, Any]:
        from assetforge.tts import batches

        batches.sync(lib)
        if batches.batches(lib, open_only=True):
            watch_narration(req.server.home)
        return narration.summary(lib, _book(lib, req.match["bid"]), req.match["bid"])

    @router.route("GET", r"/book-media/(?P<bid>[a-z0-9-]+)/(?P<path>.+)")
    def book_media(req: Request, lib: Library) -> Any:
        project = _book(lib, req.match["bid"])
        path = (project.root / req.match["path"]).resolve()
        allowed = [(project.root / "images").resolve(), (project.root / "audio").resolve()]
        if not any(folder in path.parents for folder in allowed) or not path.is_file() or path.suffix == ".tmp":
            raise NotFoundError("Not one of this book's images or narration takes")
        return FileResponse(path, mimetypes.guess_type(path.name)[0], cache="max-age=3600")


# ---------------------------------------------------------------------- the art lab (book/lab.py)


def _lab_work(home: Path, task: Any, kind: str, body: dict[str, Any]) -> None:
    from assetforge.book import lab

    try:
        task.wait_turn()
        with Library(home) as lib:
            root = lab.lab_root(home)
            if kind == "world":
                style_id, step = str(body["world"]), str(body.get("step") or "sheets")
                task.step(f"Painting {style_id}'s story {'sheets' if step == 'sheets' else 'frames'}")
                fn = lab.world_sheets if step == "sheets" else lab.world_frames
                extra = {"only": body.get("only")} if step == "sheets" else {"frames": body.get("frames"), "fix": body.get("fix") or ""}
                result: Any = fn(lib, root, style_id, image_provider=body.get("image_provider") or None, **extra)
            elif kind == "showcase":
                task.step("Painting each style in its own scene")
                result = lab.showcase(lib, root, image_provider=body.get("image_provider") or None,
                                           text_provider=body.get("text_provider") or None)  # fmt: skip
            elif kind == "run":
                task.step(f"Painting scene {body.get('scene', 'A')}")
                style = body.get("styles") or None
                fix = {style[0]: body["fix"]} if body.get("fix") and style and len(style) == 1 else None
                result = lab.run(lib, root, str(body.get("scene") or "A"), style, fix=fix,
                                      image_provider=body.get("image_provider") or None, model=body.get("model") or None,
                                      text_provider=body.get("text_provider") or None)  # fmt: skip
            else:
                task.step(f"Reviewing {body['item']}")
                result = lab.review(lib, root, str(body["item"]), fresh=True, provider=body.get("text_provider") or None)
            task.succeed(result)
    except AssetForgeError as exc:
        task.fail(exc.to_dict())
    except Exception as exc:  # noqa: BLE001 - reported to the UI
        task.fail(InternalError(f"{type(exc).__name__}: {exc}").to_dict())
    finally:
        if not task.ended:
            task.succeed()
        task.close()


def _lab_task(home: Path, lib: Library, kind: str, title: str, body: dict[str, Any]) -> dict[str, Any]:
    from assetforge.core import tasks

    with _lock:
        probe = {"id": "", "story": "lab", "locks": ["lab"], "created_at": time.time() + 1}
        blockers = tasks.conflicting(lib, probe)
        task = tasks.create(home, f"lab.{kind}", title=title, story="lab", project="fablewood-art-lab", started_by="app",
                            request=body, locks=("lab",), cancellable=False, retryable=True, result_link="#/lab",
                            queued=bool(blockers))  # fmt: skip
    threading.Thread(target=_lab_work, args=(home, task, kind, body), daemon=True, name=f"lab-{kind}").start()
    return {"task_id": task.id, "queued": bool(blockers)}


def register_lab_routes(router: Router) -> None:
    from assetforge.book import lab

    @router.route("GET", "/api/lab")
    def lab_state(req: Request, lib: Library) -> dict[str, Any]:
        try:
            root = lab.lab_root(lib.paths.home)
        except NotFoundError:
            return {"registered": False}
        from assetforge.core import tasks

        return {"registered": True, **lab.state(root), "tasks": tasks.list_tasks(lib, story="lab", limit=8, full=True)}

    @router.route("POST", "/api/lab/run")
    def lab_run(req: Request, lib: Library) -> dict[str, Any]:
        body = dict(req.body or {})
        spec = lab.load_spec(lab.lab_root(lib.paths.home))
        if body.get("world"):
            if body["world"] not in (spec.get("worlds") or {}):
                raise InvalidInputError(f"No story world for {body['world']}")
            return _lab_task(req.server.home, lib, "world", f"Art lab: {body['world']} story {body.get('step') or 'sheets'}", body)
        if body.get("showcase"):
            return _lab_task(req.server.home, lib, "showcase", "Art lab: each style in its own scene", body)
        scene = str(body.get("scene") or "A")
        if scene not in spec["scenes"]:
            raise InvalidInputError(f"Unknown scene {scene!r}")
        styles_ = body.get("styles") or list(spec["styles"])
        return _lab_task(req.server.home, lib, "run", f"Art lab: scene {scene} × {len(styles_)} style(s)", body)

    @router.route("POST", "/api/lab/review")
    def lab_review(req: Request, lib: Library) -> dict[str, Any]:
        body = dict(req.body or {})
        if not body.get("item"):
            raise InvalidInputError("Which item?")
        return _lab_task(req.server.home, lib, "review", f"Art lab: review {body['item']}", body)

    @router.route("POST", "/api/lab/lock")
    def lab_lock(req: Request, lib: Library) -> dict[str, Any]:
        return lab.lock(lab.lab_root(lib.paths.home), str((req.body or {}).get("style")))

    @router.route("POST", "/api/lab/verdict")
    def lab_verdict(req: Request, lib: Library) -> dict[str, Any]:
        body = dict(req.body or {})
        return lab.set_verdict(lab.lab_root(lib.paths.home), str(body.get("item")), verdict=body.get("verdict"),
                               rating=body.get("rating"), comment=body.get("comment"))  # fmt: skip

    @router.route("GET", r"/lab-media/(?P<path>.+)")
    def lab_media(req: Request, lib: Library) -> Any:
        root = lab.lab_root(lib.paths.home).resolve()
        path = (root / req.match["path"]).resolve()
        allowed = [(root / d).resolve() for d in ("benchmarks", "references", "styles", "character_bibles", "environment_bibles",
                                                   "continuity_tests", "animation_tests", "approved_style_locks")]  # fmt: skip
        if not any(a in path.parents for a in allowed) or not path.is_file():
            raise NotFoundError("Not one of the lab's pictures")
        return FileResponse(path, mimetypes.guess_type(path.name)[0], cache="max-age=3600")
