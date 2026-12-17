"""Picture-book writing, phase by phase: init → concept → cast → plan → write → brief → assemble (+ check).

Every model call goes through `llm.structured.generate` (cached by fingerprint, persisted under `jobs/`, validated
with one repair round, provider fallback), exactly like the visual-novel steps. A stage that changes makes the stages
after it stale: they are set aside (`.back`) so nothing is painted or read from an older version of the story.
`import_markdown` brings in an existing open-licensed book instead of writing one.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from assetforge.book import lint as book_lint
from assetforge.book import offline, prompts, styles
from assetforge.book.models import (Book, BookConfig, Briefs, Cast, Concept, Interaction, Layout, Page, PageDraft, Plan, Taps,
                                    Source)  # fmt: skip
from assetforge.book.project import FILES, BookProject
from assetforge.config import Settings, load_settings
from assetforge.core.util import slugify
from assetforge.errors import ConflictError, InvalidInputError, NotFoundError
from assetforge.llm import plans
from assetforge.llm.base import TextCall
from assetforge.llm.structured import Structured, generate
from assetforge.story.project import write_atomic

if TYPE_CHECKING:
    from assetforge.core.catalog import Library

STAGES = ["concept", "cast", "plan", "pages", "assembled"]  # the files each stage writes, in order
LABELS = {"concept": "Concept", "cast": "Cast", "plan": "Page plan", "pages": "Words", "briefs": "Illustration briefs",
          "art": "Art", "taps": "Story taps", "spots": "Tap spots", "assembled": "Assembled"}  # fmt: skip


@dataclass
class Ctx:
    lib: Library
    project: BookProject
    provider: str | None = None
    model: str | None = None
    fresh: bool = False
    settings: Settings | None = None
    allow_paid: bool = False
    calls: list[dict[str, Any]] = field(default_factory=list)

    @property
    def config(self) -> BookConfig:
        return self.project.config


def _ask(ctx: Ctx, task: str, prompt: str, model: type, builder: Any, *, images: list[Path] | None = None,
         system: str | None = None) -> Any:
    config = ctx.config
    settings = ctx.settings or load_settings(ctx.lib.paths.home)
    timeout = float(settings.get("ASSETFORGE_TEXT_TIMEOUT") or 600)
    call = TextCall(prompt=prompt, system=system or prompts.system(config), model=ctx.model or config.model,
                    timeout=timeout, task=f"book.{task}", offline=builder, images=list(images or []))  # fmt: skip
    resolved = plans.resolve(call.task, settings, home=ctx.lib.paths.home, story_plan=config.ai,
                             override_provider=ctx.provider or config.provider, override_model=ctx.model or config.model,
                             allow_paid=ctx.allow_paid)  # fmt: skip
    result: Structured = generate(ctx.lib, call, model, provider=ctx.provider or config.provider, fresh=ctx.fresh,
                                  settings=settings, project=config.asset_project, resolved=resolved)  # fmt: skip
    ctx.calls.append({"task": task, "job_id": result.job_id, "provider": result.provider, "model": result.model,
                      "reused": result.reused, "billing": result.billing})  # fmt: skip
    return result.data


def _ask_vision(ctx: Ctx, task: str, prompt: str, model: type, builder: Any, images: list[Path], system: str) -> Any:
    """A structured call that looks at pictures (subscription CLIs that can see images)."""
    return _ask(ctx, task, prompt, model, builder, images=images, system=system)


def _save_stage(ctx: Ctx, part: str, value: Any) -> bool:
    """Save a stage; when its content changed, set aside every later stage. Returns True when it changed."""
    path = ctx.project.path(part)
    new = value.model_dump_json(indent=2, exclude_none=True) + "\n"
    changed = not path.exists() or path.read_text() != new
    if changed:
        ctx.project.save(part, value)
        later = STAGES[STAGES.index(part) + 1:]
        # An imported book's words are its source text, never set aside by a new cast.
        ctx.project.drop(*[s for s in later if not (ctx.config.imported and s == "pages")])
    return changed


def _need(project: BookProject, part: str) -> Any:
    return project.load(part)


# ---------------------------------------------------------------------- init


def default_dir(title: str) -> Path:
    return Path.cwd() / "book" / slugify(title)


def init(directory: str | Path | None, *, title: str, force: bool = False, **options: Any) -> BookProject:
    slug = slugify(options.pop("slug", None) or title)
    if not slug:
        raise InvalidInputError("The title needs letters or digits")
    project = BookProject(directory or default_dir(title))
    if project.has("config") and not force:
        raise ConflictError(f"A book already exists in {project.root}", hint="Pass --force to replace its config")
    options = {k: v for k, v in options.items() if v is not None}
    if "style" in options:  # an imported book records the family it is closest to; an original must be enabled
        options["style"] = (styles.get if options.get("source") else styles.require_enabled)(options["style"]).id
    config = BookConfig(title=title, slug=slug, style_version=styles.VERSION, **options)
    project.save("config", config)
    return project


# ---------------------------------------------------------------------- writing stages


def concept(ctx: Ctx) -> Concept:
    data: Concept = _ask(ctx, "concept", prompts.concept_prompt(ctx.config), Concept, offline.concept(ctx.config))
    _save_stage(ctx, "concept", data)
    return data


def _spine(ctx: Ctx) -> Any:
    """What later stages are held to: the concept, or for an imported book its own words."""
    if ctx.config.imported:
        draft: PageDraft = _need(ctx.project, "pages")
        return {"title": ctx.config.title, "pages": [{"n": p.n, "text": p.text} for p in draft.pages]}
    return _need(ctx.project, "concept")


def cast(ctx: Ctx) -> Cast:
    if ctx.config.keeps_art:
        raise InvalidInputError("An imported book keeps its own art", hint="Import with --new-art to paint it anew")
    con = _spine(ctx)
    data: Cast = _ask(ctx, "cast", prompts.cast_prompt(ctx.config, con), Cast, offline.cast(ctx.config))
    ids = [c.id for c in data.characters]
    if len(set(ids)) != len(ids):
        raise InvalidInputError("The cast has two characters with the same id", ids=ids)
    _save_stage(ctx, "cast", data)
    return data


def plan(ctx: Ctx) -> Plan:
    config = ctx.config
    con, cst = _need(ctx.project, "concept"), _need(ctx.project, "cast")
    data: Plan = _ask(ctx, "plan", prompts.plan_prompt(config, con, cst), Plan, offline.plan(config))
    pages = sorted(data.pages, key=lambda p: p.n)
    if [p.n for p in pages] != list(range(1, config.pages + 1)):
        raise InvalidInputError(f"The plan must cover pages 1..{config.pages}", got=[p.n for p in pages])
    data = Plan(pages=pages)
    _save_stage(ctx, "plan", data)
    return data


def write(ctx: Ctx) -> PageDraft:
    """The words of every page, held to the plan: a page keeps the plan's beat and interactions when the writer
    dropped or invented some (the plan is where interactions are decided)."""
    config = ctx.config
    con, cst, pln = _need(ctx.project, "concept"), _need(ctx.project, "cast"), _need(ctx.project, "plan")
    data: PageDraft = _ask(ctx, "pages", prompts.pages_prompt(config, con, cst, pln), PageDraft, offline.pages(config))
    written = {p.n: p for p in data.pages}
    missing = [p.n for p in pln.pages if p.n not in written]
    if missing:
        raise InvalidInputError("The writer skipped pages", missing=missing, hint="Run `book write --fresh`")
    pages = []
    for planned in pln.pages:
        page = written[planned.n]
        planned_inter = [planned.interaction] if planned.interaction and planned.interaction.kind != "none" else []
        live = [i for i in page.interactions if i.kind != "none"]
        inter = live if len(live) == len(planned_inter) else planned_inter
        pages.append(page.model_copy(update={"beat": page.beat or planned.beat, "interactions": inter}))
    data = PageDraft(pages=pages)
    _save_stage(ctx, "pages", data)
    return data


def brief(ctx: Ctx) -> PageDraft:
    """Stage 5: the bible's generation contract for every page, written into pages.json (`illustration`, layout)."""
    config = ctx.config
    if config.keeps_art:
        raise InvalidInputError("An imported book already has its art", hint="Run `book assemble`")
    con, cst, draft = _spine(ctx), _need(ctx.project, "cast"), _need(ctx.project, "pages")
    data: Briefs = _ask(ctx, "brief", prompts.briefs_prompt(config, con, cst, draft), Briefs, offline.briefs(config))
    by_n = {b.n: b for b in data.briefs}
    known = {c.id for c in cst.characters}
    places = {p.id for p in cst.places}
    pages = []
    for page in draft.pages:
        b = by_n.get(page.n)
        if b is None:
            raise InvalidInputError(f"No illustration brief for page {page.n}", hint="Run `book brief --fresh`")
        ill = b.illustration.model_copy(update={"characters": [c for c in b.illustration.characters if c in known],
                                                "place": b.illustration.place if b.illustration.place in places else ""})
        pages.append(page.model_copy(update={"illustration": ill, "layout": Layout(card=b.card, focus=page.layout.focus)}))
    data_pages = PageDraft(pages=pages)
    _save_stage(ctx, "pages", data_pages)
    return data_pages


def taps(ctx: Ctx) -> PageDraft:
    """The story taps of a book whose words were imported: planned from each page's words and picture, saved into
    pages.json (an original book plans them in its page plan). Boxes are placed afterwards on the art (`book spots`)."""
    config = ctx.config
    if not config.imported or config.keeps_art:
        raise InvalidInputError("Taps are planned this way only for imported words with new art",
                                hint="An original book plans its taps in `book plan`")  # fmt: skip
    draft: PageDraft = _need(ctx.project, "pages")
    data: Taps = _ask(ctx, "taps", prompts.taps_prompt(config, draft), Taps, offline.taps(config))
    by_n = {t.n: t.interaction for t in data.pages if t.interaction and t.interaction.kind != "none"}
    limit = book_lint.max_interactions(config.age)
    pages = [p.model_copy(update={"interactions": [by_n[p.n]][:limit] if p.n in by_n else []}) for p in draft.pages]
    out = PageDraft(pages=pages)
    _save_stage(ctx, "pages", out)
    return out


# ---------------------------------------------------------------------- import


_PAGE = re.compile(r"^##\s*(?:page\s*)?(\d+)\s*$", re.IGNORECASE)
_IMG = re.compile(r"^!\[[^\]]*\]\(([^)]+)\)\s*$")


def import_markdown(directory: str | Path, source_file: str | Path, *, source: Source, force: bool = False,
                    **options: Any) -> BookProject:  # fmt: skip
    """Import an existing book written as Markdown: `# Title`, then `## Page N` sections with an optional
    `![](image)` line and the page's lines. `## Cover` may hold the cover image. Images are copied into
    `images/`. The text is kept exactly; imported books keep their licence and credit (`source`)."""
    src = Path(source_file).expanduser().resolve()
    if not src.exists():
        raise NotFoundError(f"{src} not found")
    title, pages, cover, current = "", [], None, None
    for raw in src.read_text().splitlines():
        line = raw.strip()
        if line.startswith("# ") and not title:
            title = line[2:].strip()
            continue
        if re.match(r"^##\s*cover\s*$", line, re.IGNORECASE):
            current = "cover"
            continue
        m = _PAGE.match(line)
        if m:
            current = {"n": int(m.group(1)), "text": [], "image": None}
            pages.append(current)
            continue
        img = _IMG.match(line)
        if img:
            if current == "cover":
                cover = img.group(1)
            elif isinstance(current, dict):
                current["image"] = img.group(1)
            continue
        if line and isinstance(current, dict):
            current["text"].append(line)
    if not title or not pages:
        raise InvalidInputError("Expected '# Title' and at least one '## Page N' section", file=str(src))
    project = init(directory, title=title, force=force, source=source, pages=max(4, min(24, len(pages))), **options)
    images = project.root / "images"

    def copy(rel: str | None) -> str | None:
        if not rel:
            return None
        path = (src.parent / rel).resolve()
        if not path.exists():
            raise NotFoundError(f"Image {rel} not found next to {src.name}")
        images.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, images / path.name)
        return f"images/{path.name}"

    draft = PageDraft(pages=[Page(n=i + 1, text=p["text"], image=copy(p["image"])) for i, p in enumerate(pages)])
    project.save("pages", draft)
    if cover:
        write_atomic(project.root / "cover.txt", (copy(cover) or "") + "\n", backup=False)
    return project


# ---------------------------------------------------------------------- assemble, check, status


def assemble(ctx: Ctx) -> Book:
    project, config = ctx.project, ctx.config
    draft: PageDraft = _need(project, "pages")
    cover_file = project.root / "cover.txt"
    from assetforge.book import narration

    book = Book(title=config.title, slug=config.slug, age=config.age, style=config.style, language=config.language,
                source=config.source, concept=project.load("concept") if project.has("concept") else None,  # type: ignore[arg-type]
                characters=project.load("cast").characters if project.has("cast") else [],  # type: ignore[attr-defined]
                cover=cover_file.read_text().strip() or None if cover_file.exists() else None,
                title_narration=narration.approved_paths(project).get(0),
                pages=_with_narration(project, draft.pages))  # fmt: skip
    project.save("assembled", book)
    return book


def _with_narration(project: BookProject, pages: list[Page]) -> list[Page]:
    """Each page carries its approved narration take (book/narration.py), if a person approved one."""
    from assetforge.book import narration

    approved = narration.approved_paths(project)
    return [p.model_copy(update={"narration": approved.get(p.n)}) for p in pages]


def check(project: BookProject) -> dict[str, Any]:
    config = project.config
    draft: PageDraft = _need(project, "pages")
    cst = project.load("cast") if project.has("cast") else None
    issues = book_lint.lint(config, draft.pages, cst)  # type: ignore[arg-type]
    report = {"errors": sum(i.level == "error" for i in issues), "warnings": sum(i.level == "warning" for i in issues),
              "issues": [i.model_dump() for i in issues]}  # fmt: skip
    write_atomic(project.root / "lint.json", __import__("json").dumps(report, indent=2) + "\n", backup=False)
    return report


def status(project: BookProject) -> dict[str, Any]:
    """Which stages are done and what comes next. An imported book starts with its words already written."""
    config = project.config
    briefed = painted = placed = False
    if project.has("pages"):
        draft: PageDraft = project.load("pages")  # type: ignore[assignment]
        briefed = bool(draft.pages) and all(p.illustration for p in draft.pages)
        painted = bool(draft.pages) and all(p.image and (project.root / p.image).is_file() for p in draft.pages)
        placed = all(t.box for p in draft.pages for i in p.interactions for t in i.targets)
    order = (["pages", "spots", "assembled"] if config.keeps_art
             else ["pages", "cast", "briefs", "art", "taps", "spots", "assembled"] if config.imported
             else ["concept", "cast", "plan", "pages", "briefs", "art", "spots", "assembled"])  # fmt: skip
    tapped = project.has("pages") and any(p.interactions for p in project.load("pages").pages)  # type: ignore[attr-defined]
    derived = {"briefs": briefed, "art": painted, "taps": tapped, "spots": placed}  # read from the pages, not a file of their own
    done = {s: derived[s] if s in derived else project.has(s) for s in order}
    nxt = next((s for s in order if not done[s]), None)
    command = {"concept": "concept", "cast": "cast", "plan": "plan", "pages": "write", "briefs": "brief", "art": "paint",
               "taps": "taps", "spots": "spots", "assembled": "assemble"}  # fmt: skip
    return {"title": config.title, "slug": config.slug, "style": config.style, "age": config.age,
            "imported": config.imported, "root": str(project.root),
            "stages": [{"stage": s, "label": LABELS[s], "done": done[s]} for s in order],
            "next": nxt, "next_command": f"assetforge book {command[nxt]}" if nxt else None}  # fmt: skip


RUN_ORDER = [("concept", concept), ("cast", cast), ("plan", plan), ("pages", write), ("briefs", brief)]


def run(ctx: Ctx, *, until: str | None = None) -> dict[str, Any]:
    """Every writing stage not done yet, in order, then assemble and check. Stops after `until`."""
    if ctx.config.keeps_art:
        raise InvalidInputError("An imported book keeps its own words and art", hint="Run `book assemble`")
    ran = []
    for name, fn in RUN_ORDER:
        if ctx.config.imported and name not in ("cast", "briefs"):  # its words are already written
            continue
        st = {s["stage"]: s["done"] for s in status(ctx.project)["stages"]}
        if not st.get(name) or ctx.fresh:
            fn(ctx)
            ran.append(name)
        if until == name:
            break
    assembled = None
    if until is None:
        assemble(ctx)
        assembled = True
    return {"ran": ran, "assembled": bool(assembled), "check": check(ctx.project)}


__all__ = ["FILES", "STAGES", "Ctx", "assemble", "brief", "cast", "check", "concept", "import_markdown", "init", "plan",
           "run", "status", "write", "Interaction"]  # fmt: skip
