"""`assetforge tts …` and `assetforge book narrate`: narration for picture books (Gemini TTS, batched).

Paid commands (`tts submit`, `tts audition`) print the estimate and stop unless `--yes` is given: no silent spend.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markup import escape

from assetforge.book import narration as N
from assetforge.book import steps
from assetforge.book.project import register
from assetforge.cli_book import Dir, Fresh, Model, Provider, find_dir
from assetforge.cli_common import JsonOpt, session
from assetforge.errors import InvalidInputError, PolicyError
from assetforge.tts import batches
from assetforge.tts import voices as V

tts_app = typer.Typer(help="Narration for picture books: Gemini TTS through the Batch API (half price), tracked so no "
                           "page is lost or paid for twice.", no_args_is_help=True)  # fmt: skip
Pages = Annotated[list[int] | None, typer.Option("--page", "-p", help="Only these page numbers (repeat).")]
Yes = Annotated[bool, typer.Option("--yes", help="Spend: without it the command only prints the estimate.")]
MaxCost = Annotated[float | None, typer.Option(help="Refuse if the estimate is above this many USD.")]


def _book(s: Any, directory: Path | None) -> tuple[Any, str]:
    project = find_dir(directory)
    return project, register(s.lib.paths.home, project)


def _pages_table(c: Console, pages: list[dict[str, Any]]) -> None:
    for p in pages:
        colour = {"approved": "green", "ready": "cyan", "failed": "red", "in_batch": "yellow", "queued": "yellow"}.get(p["state"], "dim")
        extra = f" {p['seconds']:.1f}s" if p.get("seconds") else ""
        err = f" [red]{escape(str(p['error']))}[/red]" if p.get("error") else ""
        c.print(f"  page {p['n']:>2}  [{colour}]{p['state']}[/{colour}]{extra}{err}")


# ---------------------------------------------------------------------- the book's script


def narrate(ctx: typer.Context, directory: Dir = None, provider: Provider = None, model: Model = None, fresh: Fresh = False,
            json_: JsonOpt = False) -> None:  # fmt: skip
    """Draft the narration script: a voice from the locked cast, a style per line, vocal tags only where needed."""
    with session(ctx, json_) as s:
        project, bid = _book(s, directory)
        c = steps.Ctx(lib=s.lib, project=project, provider=provider, model=model, fresh=fresh)
        script = N.draft(c)

        def human(con: Console) -> None:
            con.print(f"Voice: [bold]{script.voice}[/bold] ({escape(script.reason)})")
            tags = sum(len(V.TAG.findall(line.text)) for p in script.pages for line in p.lines)
            con.print(f"{len(script.pages)} pages, {tags} vocal tag(s). Saved {N.path(project)}")

        s.out.emit({"book": bid, "script": script.model_dump(mode="json"), "calls": c.calls}, human)


@tts_app.command("script")
def script_(ctx: typer.Context, directory: Dir = None, json_: JsonOpt = False) -> None:
    """The book's narration: voice, check, and every page's take and state."""
    with session(ctx, json_) as s:
        project, bid = _book(s, directory)
        out = N.summary(s.lib, project, bid)

        def human(con: Console) -> None:
            sc = out["script"]
            if not sc:
                con.print("No script yet: run `assetforge book narrate`")
                return
            con.print(f"Voice [bold]{sc['voice']}[/bold] · {sc['model']} · {escape(sc['base_style'])}")
            for i in out["issues"]:
                con.print(f"[red]{i['level']}[/red] {i['where']}: {escape(i['message'])}")
            _pages_table(con, out["pages"])
            if out["estimate"]:
                e = out["estimate"]
                con.print(f"To make: {e['pages']} page(s), about ${e['batch_usd']:.4f} in a batch (${e['now_usd']:.4f} now)")

        s.out.emit(out, human)


@tts_app.command("voice")
def voice_(ctx: typer.Context, voice: Annotated[str, typer.Argument(help="A voice from the locked cast.")],
           directory: Dir = None, json_: JsonOpt = False) -> None:  # fmt: skip
    """Change the book's voice. Takes in the old voice are kept; the next submit makes new takes."""
    with session(ctx, json_) as s:
        project, bid = _book(s, directory)
        script = N.set_voice(project, voice, s.lib.paths.home)
        s.out.emit({"book": bid, "voice": script.voice, "base_style": script.base_style},
                   lambda c: c.print(f"Voice is now {script.voice}"))  # fmt: skip


@tts_app.command("approve")
def approve_(ctx: typer.Context, page: Annotated[list[int], typer.Option("--page", "-p", help="Page number (repeat).")],
             directory: Dir = None, undo: Annotated[bool, typer.Option("--undo", help="Withdraw the approval.")] = False,
             json_: JsonOpt = False) -> None:  # fmt: skip
    """Approve a page's current take (a person listened to it). The reader plays only approved takes."""
    with session(ctx, json_) as s:
        project, bid = _book(s, directory)
        for n in page:
            N.approve(s.lib, project, bid, n, approved=not undo)
        steps.assemble(steps.Ctx(lib=s.lib, project=project)) if project.has("pages") else None
        s.out.emit({"book": bid, "pages": page, "approved": not undo},
                   lambda c: c.print(f"{'Withdrew' if undo else 'Approved'} page(s) {', '.join(map(str, page))}"))  # fmt: skip


# ---------------------------------------------------------------------- spending


@tts_app.command("submit")
def submit_(ctx: typer.Context, directory: Dir = None, page: Pages = None,
            now: Annotated[bool, typer.Option("--now", help="One-off calls (seconds, twice the price) instead of a batch.")] = False,
            yes: Yes = False, max_cost: MaxCost = None, json_: JsonOpt = False) -> None:  # fmt: skip
    """Make the takes the book still needs: one batch (usually minutes, at most 24 h) at half price."""
    with session(ctx, json_) as s:
        project, bid = _book(s, directory)
        est = N.estimate(s.lib, project, bid, pages=page or None)
        cost = est["now_usd" if now else "batch_usd"]
        if not est["pages"]:
            s.out.emit({"book": bid, "estimate": est, "nothing_to_do": True}, lambda c: c.print("Every page already has its take"))
            return
        if not yes:
            raise PolicyError(f"This would make {est['pages']} take(s) for about ${cost:.4f}", hint="Add --yes to spend",
                              estimate=est)  # fmt: skip
        out = N.make(s.lib, project, bid, pages=page or None, now=now, max_cost=max_cost)

        def human(c: Console) -> None:
            if out["batch"]:
                b = out["batch"]
                c.print(f"Sent batch {b['job_id']} ({len(b['keys'])} page(s), about ${cost:.4f}). "
                        "`assetforge tts sync --wait` fetches it.")  # fmt: skip
            if out["spoken"]:
                c.print(f"Made {len(out['spoken'])} take(s) now")
            if out["in_flight"]:
                c.print(f"{len(out['in_flight'])} page(s) already in a batch")

        s.out.emit({"book": bid, "estimate": est, **out}, human)


@tts_app.command("audition")
def audition_(ctx: typer.Context, page: Annotated[int, typer.Option("--page", "-p", help="The page every voice reads.")] = 1,
              voices: Annotated[str, typer.Option(help="all | cast | comma-separated names")] = "cast",
              directory: Dir = None, yes: Yes = False, json_: JsonOpt = False) -> None:  # fmt: skip
    """One page in many voices, as one batch, into the book's audio/_audition/."""
    with session(ctx, json_) as s:
        project, bid = _book(s, directory)
        names = (list(V.VOICES) if voices == "all" else [e["voice"] for e in V.cast(s.lib.paths.home)] if voices == "cast"
                 else [V.voice_name(v) for v in voices.split(",") if v.strip()])  # fmt: skip
        if not names:
            raise InvalidInputError("No voices: lock a cast first, or pass --voices all")
        if not yes:
            words = len(" ".join(N._pages(project).get(page, [])).split())
            est = batches.estimate(s.lib, V.DEFAULT_MODEL, "batch", [words] * len(names))
            raise PolicyError(f"{len(names)} voice(s) reading page {page}: about ${est:.4f}", hint="Add --yes to spend")
        out = N.audition(s.lib, project, bid, page=page, voices=names)
        s.out.emit({"book": bid, "voices": names, **out},
                   lambda c: c.print(f"Sent {len(out['queued'])} audition take(s); `assetforge tts sync --wait` fetches them"))  # fmt: skip


# ---------------------------------------------------------------------- the ledger


@tts_app.command("sync")
def sync_(ctx: typer.Context, wait: Annotated[bool, typer.Option("--wait", help="Keep polling until every open batch ends.")] = False,
          json_: JsonOpt = False) -> None:  # fmt: skip
    """Poll open batches; download, save and check the takes of finished ones. Safe to run any time."""
    with session(ctx, json_) as s:
        res = batches.watch(s.lib) if wait else batches.sync(s.lib)

        def human(c: Console) -> None:
            if not res:
                c.print("No open batches")
            for b in res:
                c.print(f"{b['job_id']}  {b['phase']}  {b.get('remote_state') or ''}  {b['counts']}")

        s.out.emit({"batches": res}, human)


@tts_app.command("status")
def status_(ctx: typer.Context, json_: JsonOpt = False) -> None:
    """Recent batches and the ledger totals."""
    with session(ctx, json_) as s:
        res = {"batches": batches.batches(s.lib, limit=20), "audit": batches.audit(s.lib)}

        def human(c: Console) -> None:
            for b in res["batches"]:
                cost = f"${b['cost_usd']:.4f}" if b["cost_usd"] is not None else f"~${b['estimate_usd'] or 0:.4f}"
                c.print(f"{b['job_id']}  {b['tier']:8} {b['phase']:10} {len(b['keys'])} page(s)  {cost}  {b['created_at']}")
            c.print(f"Takes: {res['audit']['items']}  open batches: {res['audit']['open_batches']}")

        s.out.emit(res, human)


@tts_app.command("retry")
def retry_(ctx: typer.Context, directory: Dir = None, json_: JsonOpt = False) -> None:
    """Give the book's failed takes a fresh set of attempts (then `tts submit`)."""
    with session(ctx, json_) as s:
        _, bid = _book(s, directory)
        keys = batches.retry(s.lib, book=bid)
        s.out.emit({"book": bid, "requeued": keys}, lambda c: c.print(f"{len(keys)} take(s) queued again"))


@tts_app.command("cancel")
def cancel_(ctx: typer.Context, job: Annotated[str, typer.Argument(help="Batch job id (job_…).")], json_: JsonOpt = False) -> None:
    """Stop waiting for a batch; its pages go back to the queue."""
    with session(ctx, json_) as s:
        b = batches.cancel(s.lib, job)
        s.out.emit({"batch": b}, lambda c: c.print(f"{job}: {b['phase']}"))


@tts_app.command("audit")
def audit_(ctx: typer.Context, json_: JsonOpt = False) -> None:
    """Nothing lost: every batch's pages accounted for, every finished take on disk and unchanged. Read-only."""
    with session(ctx, json_) as s:
        res = batches.audit(s.lib)

        def human(c: Console) -> None:
            c.print("[green]Nothing lost[/green]" if res["ok"] else f"[red]{len(res['problems'])} problem(s)[/red]")
            for p in res["problems"]:
                c.print(f"  {p}")
            c.print(f"Takes: {res['items']}  open batches: {res['open_batches']}")

        s.out.emit(res, human, status="ok" if res["ok"] else "partial")


# ---------------------------------------------------------------------- voices


@tts_app.command("voices")
def voices_(ctx: typer.Context, json_: JsonOpt = False) -> None:
    """The 30 built-in voices; the locked cast is marked."""
    with session(ctx, json_) as s:
        locked = {e["voice"]: e for e in V.cast(s.lib.paths.home)}
        rows = [{"voice": v, "descriptor": d, "locked": v in locked, "fits": locked.get(v, {}).get("fits", [])}
                for v, d in V.VOICES.items()]  # fmt: skip

        def human(c: Console) -> None:
            for r in rows:
                mark = " [green]locked[/green] " + ", ".join(r["fits"]) if r["locked"] else ""
                c.print(f"{r['voice']:14} {r['descriptor']}{mark}")

        s.out.emit({"voices": rows, "cast_file": str(V.cast_file(s.lib.paths.home) or "")}, human)


@tts_app.command("cast")
def cast_(ctx: typer.Context, file: Annotated[Path | None, typer.Option("--file", "-f", help="Register this voice_locks.yaml.")] = None,
          json_: JsonOpt = False) -> None:  # fmt: skip
    """Show the locked voice cast, or register the YAML file that holds it."""
    with session(ctx, json_) as s:
        if file is not None:
            V.register_cast(s.lib.paths.home, file)
        locked = V.cast(s.lib.paths.home)
        s.out.emit({"file": str(V.cast_file(s.lib.paths.home) or ""), "cast": locked},
                   lambda c: [c.print(f"{e['voice']:14} {e['role']:9} {', '.join(e['fits'])}") for e in locked] or
                   c.print("No cast locked: `assetforge tts cast --file voice_locks.yaml`"))  # fmt: skip
