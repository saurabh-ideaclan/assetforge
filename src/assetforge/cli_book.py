"""`assetforge book …`: picture books for young children (Fablewood), written phase by phase with the signed-in LLM
(concept → cast → plan → write → brief → assemble), or imported from an open-licensed book; checked against the
Fablewood rules. Art, tap spots on the art (AI suggests, a person drags) and the web reader come next
(docs/picture-books.md)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markup import escape

from assetforge.book import steps, styles
from assetforge.book.models import Source
from assetforge.book.project import BookProject, register
from assetforge.cli_common import JsonOpt, session
from assetforge.errors import InvalidInputError

book_app = typer.Typer(help="Picture books for young children: write them phase by phase with your signed-in LLM, or "
                            "import an open-licensed book, then check them against the Fablewood rules.",
                       no_args_is_help=True)  # fmt: skip

Dir = Annotated[Path | None, typer.Option("--dir", "-d", help="Book folder (default: ./book.json here, or the only book "
                                                              "under ./book/).")]  # fmt: skip
Provider = Annotated[str | None, typer.Option(help="claude-cli | codex-cli | gemini-cli | fake | auto (default: the "
                                                   "book's, then $ASSETFORGE_TEXT_PROVIDER).")]  # fmt: skip
Model = Annotated[str | None, typer.Option(help="Model for that provider (e.g. sonnet, opus).")]
Fresh = Annotated[bool, typer.Option("--fresh", help="Ask again instead of reusing the stored answer.")]


def find_dir(directory: Path | None) -> BookProject:
    if directory is not None:
        return BookProject(directory)
    here = Path.cwd()
    if (here / "book.json").exists():
        return BookProject(here)
    found = sorted(p.parent for p in (here / "book").glob("*/book.json"))
    if len(found) == 1:
        return BookProject(found[0])
    raise InvalidInputError("Which book? Pass --dir", candidates=[str(p) for p in found])


def _ctx(s: Any, directory: Path | None, provider: str | None, model: str | None, fresh: bool = False) -> steps.Ctx:
    project = find_dir(directory)
    register(s.lib.paths.home, project)
    return steps.Ctx(lib=s.lib, project=project, provider=provider, model=model, fresh=fresh)


def _calls(c: Console, ctx: steps.Ctx) -> None:
    for call in ctx.calls:
        how = "reused" if call["reused"] else call["billing"]
        c.print(f"[dim]{call['task']}: {call['provider']} {call['model']} ({how}, {call['job_id']})[/dim]")


def _status_lines(c: Console, st: dict[str, Any]) -> None:
    for stage in st["stages"]:
        mark = "[green]done[/green]" if stage["done"] else "[dim]to do[/dim]"
        c.print(f"  {mark}  {stage['label']}")
    if st["next_command"]:
        c.print(f"Next: {st['next_command']} --dir {st['root']}")


def _issues(c: Console, report: dict[str, Any]) -> None:
    for i in report["issues"]:
        colour = "red" if i["level"] == "error" else "yellow"
        c.print(f"[{colour}]{i['level']}[/{colour}] {escape(i['where'])}: {escape(i['message'])}")
    c.print(f"{report['errors']} errors, {report['warnings']} warnings")


@book_app.command("styles")
def styles_(ctx: typer.Context, json_: JsonOpt = False) -> None:
    """The Fablewood style families (one per book). Only FW-01 is enabled for new books for now."""
    with session(ctx, json_) as s:
        rows = [{"id": st.id, "name": st.name, "best_for": st.best_for, "ages": st.ages, "interaction": st.interaction,
                 "launch": st.launch, "enabled": st.enabled, "lock": st.lock} for st in styles.STYLES.values()]  # fmt: skip

        def human(c: Console) -> None:
            for r in rows:
                star = " [green](enabled)[/green]" if r["enabled"] else " [dim](later)[/dim]"
                c.print(f"[bold]{r['id']}[/bold] {r['name']}{star}: {r['best_for']}")

        s.out.emit({"version": styles.VERSION, "styles": rows}, human)


@book_app.command("init")
def init_(
    ctx: typer.Context,
    title: Annotated[str, typer.Argument(help="Book title.")],
    idea: Annotated[str, typer.Option("--idea", "-i", help="What the book is about, in a sentence or two.")] = "",
    directory: Dir = None,
    age: Annotated[str, typer.Option(help="4-5, 5-6 or 6-8.")] = "4-5",
    style: Annotated[str, typer.Option(help="Style family (`book styles`); only FW-01 is enabled for now.")] = "FW-01",
    pages: Annotated[int, typer.Option(help="Story pages (4-24).")] = 12,
    words_per_page: Annotated[int, typer.Option(help="Word limit per page.")] = 40,
    language: Annotated[str, typer.Option(help="Language of the text.")] = "English",
    provider: Provider = None,
    model: Model = None,
    force: Annotated[bool, typer.Option(help="Replace an existing book.json.")] = False,
    json_: JsonOpt = False,
) -> None:
    """Start a book folder (book.json). Next: `book make` to run every writing stage, or `book concept`."""
    with session(ctx, json_) as s:
        proj = steps.init(directory, title=title, idea=idea, age=age, style=style, pages=pages,
                          words_per_page=words_per_page, language=language, provider=provider, model=model, force=force)  # fmt: skip
        register(s.lib.paths.home, proj)
        st = steps.status(proj)

        def human(c: Console) -> None:
            c.print(f"Book [bold]{escape(title)}[/bold] ({st['style']}, ages {st['age']}) in {proj.root}")
            _status_lines(c, st)

        s.out.emit({"dir": str(proj.root), "config": proj.config.model_dump(mode="json"), "progress": st}, human)


@book_app.command("import")
def import_(
    ctx: typer.Context,
    file: Annotated[Path, typer.Argument(help="Markdown: '# Title', '## Cover' and '## Page N' sections with optional "
                                              "'![](image)' lines.")],  # fmt: skip
    license_: Annotated[str, typer.Option("--license", help="e.g. CC-BY-4.0.")],
    attribution: Annotated[str, typer.Option(help="The credit line the licence requires.")],
    directory: Dir = None,
    author: Annotated[list[str] | None, typer.Option(help="Author (repeatable).")] = None,
    illustrator: Annotated[list[str] | None, typer.Option(help="Illustrator (repeatable).")] = None,
    publisher: Annotated[str, typer.Option(help="Publisher.")] = "",
    url: Annotated[str, typer.Option(help="Where the book was found.")] = "",
    age: Annotated[str, typer.Option(help="4-5, 5-6 or 6-8.")] = "4-5",
    style: Annotated[str, typer.Option(help="Style family the book is closest to.")] = "FW-03",
    force: Annotated[bool, typer.Option(help="Replace an existing book.json.")] = False,
    json_: JsonOpt = False,
) -> None:
    """Import an existing open-licensed book (text kept exactly, licence and credit recorded) to test presentation."""
    with session(ctx, json_) as s:
        title = next((ln[2:].strip() for ln in file.expanduser().read_text().splitlines() if ln.startswith("# ")), file.stem)
        source = Source(title=title, authors=author or [], illustrators=illustrator or [], publisher=publisher, url=url,
                        license=license_, attribution=attribution)  # fmt: skip
        target = directory or steps.default_dir(title)
        proj = steps.import_markdown(target, file, source=source, force=force, age=age, style=style)
        register(s.lib.paths.home, proj)
        st = steps.status(proj)
        draft = proj.load("pages")

        def human(c: Console) -> None:
            c.print(f"Imported [bold]{escape(title)}[/bold]: {len(draft.pages)} pages into {proj.root}")
            _status_lines(c, st)

        s.out.emit({"dir": str(proj.root), "pages": len(draft.pages), "progress": st}, human)


def _stage(name: str, fn: Any, doc: str) -> None:
    def command(ctx: typer.Context, directory: Dir = None, provider: Provider = None, model: Model = None,
                fresh: Fresh = False, json_: JsonOpt = False) -> None:  # fmt: skip
        with session(ctx, json_) as s:
            c = _ctx(s, directory, provider, model, fresh)
            data = fn(c)
            st = steps.status(c.project)

            def human(con: Console) -> None:
                con.print(f"{steps.LABELS.get(name, name)} saved in {c.project.root}")
                _calls(con, c)
                _status_lines(con, st)

            s.out.emit({"stage": name, "data": data.model_dump(mode="json"), "calls": c.calls, "progress": st}, human)

    command.__doc__ = doc
    book_app.command(name)(command)


_stage("concept", steps.concept, "Stage 1: the story's spine (logline, heart, hero, problem, turn, ending, setting, refrain).")
_stage("cast", steps.cast, "Stage 2: the characters, each with a fixed look so every page draws them the same.")
_stage("plan", steps.plan, "Stage 3: page-by-page beats and the story-bound interactions.")
_stage("write", steps.write, "Stage 4: the words of every page, held to the plan.")
_stage("brief", steps.brief, "Stage 5: each page's illustration brief (the Fablewood generation contract).")
_stage("assemble", steps.assemble, "Put the book together (assembled.json) for the reader and exporters.")


@book_app.command("make")
def make(ctx: typer.Context, directory: Dir = None, provider: Provider = None, model: Model = None, fresh: Fresh = False,
         until: Annotated[str | None, typer.Option(help="Stop after this stage (concept, cast, plan, pages, briefs).")] = None,
         json_: JsonOpt = False) -> None:  # fmt: skip
    """Run every writing stage not done yet, in order, then assemble and check."""
    with session(ctx, json_) as s:
        c = _ctx(s, directory, provider, model, fresh)
        result = steps.run(c, until=until)
        st = steps.status(c.project)

        def human(con: Console) -> None:
            con.print(f"Ran: {', '.join(result['ran']) or 'nothing (all stages done)'}")
            _calls(con, c)
            _status_lines(con, st)
            _issues(con, result["check"])

        s.out.emit({**result, "calls": c.calls, "progress": st}, human)


@book_app.command("paint")
def paint(ctx: typer.Context, directory: Dir = None,
          page: Annotated[list[int] | None, typer.Option("--page", "-p", help="Only these page numbers (repeat).")] = None,
          redo: Annotated[bool, typer.Option("--redo", help="Paint again even when a painting exists.")] = False,
          image_provider: Annotated[str, typer.Option(help="auto | openai | gemini | fake")] = "auto",
          json_: JsonOpt = False) -> None:  # fmt: skip
    """Paint the pages from their briefs (character sheets first). Paid image calls, through the usual budget."""
    from assetforge.book import art

    with session(ctx, json_) as s:
        c = _ctx(s, directory, None, None)
        result = art.paint(c, pages=page or None, redo=redo, image_provider=image_provider)
        steps.assemble(c)

        def human(con: Console) -> None:
            for r in [*result["characters"], *result["pages"]]:
                con.print(f"  {r.get('character') or 'page ' + str(r.get('page'))}: {r['state']}")
            con.print(f"Painted {result['painted']}, about ${result['cost_usd']}")

        s.out.emit({**result, "progress": steps.status(c.project)}, human)


@book_app.command("spots")
def spots_(ctx: typer.Context, directory: Dir = None, provider: Provider = None, model: Model = None,
           redo: Annotated[bool, typer.Option("--redo", help="Place every target again, even ones a person placed.")] = False,
           json_: JsonOpt = False) -> None:  # fmt: skip
    """A vision model places each tap target on the painted pages (a person adjusts them in the app)."""
    from assetforge.book import art

    with session(ctx, json_) as s:
        c = _ctx(s, directory, provider, model)
        result = art.spots(c, redo=redo)
        steps.assemble(c)
        s.out.emit({**result, "calls": c.calls, "progress": steps.status(c.project)},
                   lambda con: con.print(f"Placed {result['placed']} tap spots"))


@book_app.command("check")
def check_(ctx: typer.Context, directory: Dir = None, json_: JsonOpt = False) -> None:
    """Check the words and interactions against the Fablewood rules (no model call)."""
    with session(ctx, json_) as s:
        report = steps.check(find_dir(directory))
        s.out.emit(report, lambda c: _issues(c, report))


@book_app.command("status")
def status_(ctx: typer.Context, directory: Dir = None, json_: JsonOpt = False) -> None:
    """Which stages are done and what to run next."""
    with session(ctx, json_) as s:
        st = steps.status(find_dir(directory))

        def human(c: Console) -> None:
            c.print(f"[bold]{escape(st['title'])}[/bold] ({st['style']}, ages {st['age']})")
            _status_lines(c, st)

        s.out.emit(st, human)


@book_app.command("show")
def show(ctx: typer.Context, directory: Dir = None, json_: JsonOpt = False) -> None:
    """Print the book page by page (words, interactions, briefs)."""
    with session(ctx, json_) as s:
        proj = find_dir(directory)
        draft = proj.load("pages")

        def human(c: Console) -> None:
            for p in draft.pages:
                c.print(f"[bold]Page {p.n}[/bold]" + (f"  [dim]{escape(p.beat)}[/dim]" if p.beat else ""))
                for line in p.text:
                    c.print(f"  {escape(line)}")
                for i in p.interactions:
                    targets = ", ".join(f"{t.count} × {t.label}" if t.count > 1 else t.label for t in i.targets)
                    c.print(f"  [cyan]{i.kind}[/cyan] {escape(targets)}: {escape(i.action)}")

        s.out.emit({"pages": [p.model_dump(mode="json") for p in draft.pages]}, human)
