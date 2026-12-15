"""Picture-book art: a reference sheet per character, one painting per page from its brief, and tap spots on the art.

- `characters(ctx)`: one model sheet per cast member (`book/<slug>/char/<id>`), the reference every page reuses so a
  character looks the same on every page (bible §5).
- `places(ctx)`: one empty environment plate per place (`book/<slug>/place/<id>`). A page is an edit of the page before
  when both happen in the same place, otherwise of its place's plate, so the world stays the same from page to page
  (the Art lab's story-world method; painting each page from text alone made gardens, cameras and props drift).
- When the book's style is locked in the Art lab, the lock file is the style: its recipe, exclusions, model and
  approved pictures (as references) replace the built-in style text.
- `paint(ctx, pages=…, redo=…)`: one full-scene painting per page (`book/<slug>/page/<n>`) from its illustration brief,
  the style's STYLE LOCK verbatim and the sheets of the characters on that page as references. The file is copied to
  `<book>/images/p<NN>.<ext>` and set as the page's `image`. Paid image calls go through `request.handle` (budget,
  cost and review as for every other asset); an existing painting is reused unless `redo`.
- `spots(ctx)`: a vision model looks at each painted page and places every interaction target as a box
  ([cx, cy, w, h] fractions). A person then drags them in the reader's tap-spot editor; boxes a person placed are kept.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from assetforge.book import styles
from assetforge.book.models import PageDraft
from assetforge.core.models import AssetType
from assetforge.errors import AssetForgeError, InvalidInputError, NotFoundError
from assetforge.request import AssetRequest, by_key, handle

if TYPE_CHECKING:
    from assetforge.book.steps import Ctx

# Owner, 2026-12-14: the first faces read as "AI generated" (big glossy eyes, airbrushed blush, doll skin). Faces are
# drawn like a hand-made animated series instead: simple, flat, outlined, the same small set of shapes on every page.
FACES = ("Faces are drawn simply, like a hand-made 2D animated series: a clear outline around the face, small simple "
         "eyes (a dark oval with at most one tiny highlight), simple line eyebrows and mouth, a small simple nose, flat "
         "skin colour with at most a flat soft cheek tint, hair as a few bold flat shapes. Not glossy, not airbrushed, "
         "no oversized shiny eyes, no long eyelashes, no doll-like or porcelain skin, no 3D or photoreal rendering, no "
         "generic AI-illustration face.")
ASPECT = "16:9"  # wide enough for phones; the brief keeps everything essential inside the central 4:3


def key(slug: str, *parts: Any) -> str:
    return "/".join(["book", slug, *map(str, parts)])


def _file(lib: Any, asset_id: str) -> Path:
    asset = lib.get_asset(asset_id)
    if not asset.path:
        raise NotFoundError(f"{asset_id} has no file", asset_id=asset_id)
    path = Path(asset.path)
    return path if path.is_absolute() else lib.paths.home / path


class Style(BaseModel):
    """What every prompt of this book starts from: the lock's text, or the built-in style text when not locked."""

    text: str
    avoid: str
    refs: list[str] = Field(default_factory=list)
    model: str | None = None
    provider: str | None = None
    lock: str | None = None


def style(ctx: Ctx) -> Style:
    from assetforge.book import lab

    try:
        locked = lab.lock_style(lab.lab_root(ctx.lib.paths.home), ctx.config.style)
    except NotFoundError:  # no art lab registered in this library
        locked = None
    if not locked:
        return Style(text=_lock(ctx), avoid=styles.AVOID)
    gen = locked["generation"]
    return Style(text=locked["text"], avoid=locked["avoid"], refs=locked["refs"], model=gen.get("model"),
                 provider=gen.get("provider"), lock=locked["path"])  # fmt: skip


def _request(ctx: Ctx, k: str, prompt: str, *, aspect: str, name: str, refs: list[str], provider: str,
             st: Style | None = None) -> AssetRequest:  # fmt: skip
    config = ctx.config
    if st and st.provider and provider == "auto":
        provider = st.provider
    return AssetRequest(type=AssetType.IMAGE, provider=provider, description=prompt[:400], prompt=prompt, project=config.asset_project,
                        key=k, aspect=aspect, transparent=False, quality="high", use_profile=False, name=name,
                        model=st.model if st and provider != "fake" else None,
                        references=refs, collection=config.asset_project, reuse_policy="always_generate",
                        tags=["picture-book", config.slug], purpose="picture book illustration")  # fmt: skip


def _make(ctx: Ctx, req: AssetRequest, redo: bool) -> tuple[str | None, dict[str, Any]]:
    """Reuse what is already made for this key unless `redo`; otherwise generate. Returns (asset id, report row)."""
    existing = by_key(ctx.lib, req)
    if existing and not redo:
        return existing, {"state": "exists", "asset_id": existing}
    if existing:  # a remake: the old painting stays in the library, archived, so the key finds only the new one
        from assetforge.core import review

        review.archive(ctx.lib, [existing], note="picture-book page painted again")
    result = handle(ctx.lib, req, settings=ctx.settings)
    if result.asset_id and existing == result.asset_id:  # identical bytes resolve to the copy just archived
        from assetforge.core import review

        review.restore(ctx.lib, [result.asset_id], note="identical remake")
    made = result.generated or {}
    return result.asset_id, {"state": result.state, "asset_id": result.asset_id,
                             "provider": made.get("provider") or (result.plan or {}).get("provider"),
                             "cost_usd": made.get("cost_usd")}  # fmt: skip


def _lock(ctx: Ctx) -> str:
    return styles.get(ctx.config.style).lock


def character_prompt(ctx: Ctx, c: Any, st: Style | None = None) -> str:
    st = st or Style(text=_lock(ctx), avoid=styles.AVOID)
    return (f"{st.text}\n\nCharacter model sheet for a children's picture book: {c.name}, {c.kind}. {c.look} "
            f"Personality: {c.personality}. Full body, front view, standing, friendly neutral expression, centred, on a "
            f"plain soft cream background, nothing else in frame, no reflection. {FACES} Avoid: {st.avoid}.")  # fmt: skip


def place_prompt(st: Style, place: Any) -> str:
    return (f"{st.text}\n\nAn empty establishing view of a place in a children's picture book: {place.name}. "
            f"{place.look} No people and no animals: only the place, ready for the story to happen in it. "
            f"{styles.DEVICE}. No text, letters or numbers anywhere. Avoid: {st.avoid}.")  # fmt: skip


def page_prompt(ctx: Ctx, page: Any, cast: dict[str, Any], st: Style | None = None, base: str = "") -> str:
    st = st or Style(text=_lock(ctx), avoid=styles.AVOID)
    b = page.illustration
    who = "; ".join(f"{cast[c].name} ({cast[c].kind}): {cast[c].look}" for c in b.characters if c in cast)
    corner = {"tl": "top-left", "tr": "top-right", "bl": "bottom-left", "br": "bottom-right", "b": "bottom"}[b.text_safe_zone]
    keep = {"page": "The first reference image is the page before, in the same place: keep the place, its layout, "
                    "landmarks, light and colours, and the characters' looks; change only what this page's beat needs "
                    "(poses, expressions, props, who is there; move the camera only if the composition asks). ",
            "place": "The first reference image is this place, empty: keep its layout, landmarks, light and colours "
                     "exactly, and add what this page needs. "}.get(base, "")
    return (f"{st.text}\n\n{keep}A full-bleed picture-book page, wide landscape. Story beat: {b.story_beat} "
            f"The child should notice: {b.child_should_notice}. "
            + (f"Characters (exactly as in the reference sheets): {who}. " if who else "")
            + f"Action and expression: {b.action_and_expression}. Setting: {b.setting}. "
            + (f"Things the child will tap, clearly separated and easy to see: {b.target_objects}. " if b.target_objects else "")
            + (f"{FACES} " if b.characters else "")
            + f"Composition: {b.composition}. Keep the {corner} area calm and simple, with no faces or important "
              f"objects there, because the words sit there; calm means the scene continues there plainly (sky, wall, "
              f"ground), never a blank, flat or empty panel. {styles.DEVICE}. No text, letters or numbers anywhere in "
              f"the picture. Avoid: {st.avoid}.")  # fmt: skip


def cover_prompt(ctx: Ctx, cast: dict[str, Any], st: Style, setting: str = "", *, base: bool = False) -> str:
    heroes = [c for c in cast.values() if c.role == "hero"] or list(cast.values())[:1]
    who = "; ".join(f"{c.name} ({c.kind}): {c.look}" for c in heroes[:2])
    p = (f"{st.text}\n\nThe front cover of a children's picture book called \"{ctx.config.title}\", tall portrait. "
            + (f"It shows {who}, exactly as in the reference sheets, " if who else "It shows ")
            + f"in one warm, inviting hero moment that says what the book is about"
            + (f", in {setting}" if setting else "") + ". The character faces the reader, centred in the lower two thirds. "
            f"Letter the title \"{ctx.config.title}\" across the top third as part of the illustration itself, the way a "
            f"published picture book's cover is designed: big, chunky, hand-drawn display lettering in the same style and "
            f"palette as the picture (a thick outline, a little playful bounce, letters that interact with the scene, e.g. "
            f"overlapping a tree or the sky), easy for a young child to read from across a room. Spell it exactly "
            f"\"{ctx.config.title}\", every letter correct, nothing else written anywhere (no author, no logos, no other "
            f"words). {FACES} Avoid: {st.avoid}.")  # fmt: skip
    if base:
        p = ("The first reference image is this book's cover picture: keep the picture exactly (characters, poses, "
             "place, colours, composition); only add the lettered title. ") + p
    return p


def cover(ctx: Ctx, *, redo: bool = False, image_provider: str = "auto") -> dict[str, Any]:
    """Paint the book's own cover (portrait 3:4) with its title lettered into the art, from its style and sheets.

    `redo` keeps the cover picture already made and only letters the title into it.

    Saved as `images/cover.<ext>` and named in `cover.txt`, so the shelf and the reader's cover use it instead of the
    first page."""
    project, config = ctx.project, ctx.config
    if config.keeps_art:
        raise InvalidInputError("An imported book already has its art (and its own cover)")
    cast, st = _cast(ctx), style(ctx)
    sheets = characters(ctx, image_provider=image_provider, st=st)
    heroes = [c.id for c in cast.values() if c.role == "hero"] or list(cast)[:1]
    refs = [s["asset_id"] for s in sheets if s.get("asset_id") and s["character"] in heroes][:2]
    setting = ""
    if project.has("cast") and getattr(project.load("cast"), "places", None):
        setting = project.load("cast").places[0].look  # type: ignore[attr-defined]
    old = by_key(ctx.lib, _request(ctx, key(config.slug, "cover"), "cover lookup", aspect="3:4", name="lookup", refs=[],
                                   provider=image_provider))  # fmt: skip
    base = bool(redo and old)  # a repaint keeps the approved picture and letters the title into it
    req = _request(ctx, key(config.slug, "cover"), cover_prompt(ctx, cast, st, setting, base=base), aspect="3:4",
                   name=f"{config.slug}_cover", refs=[old, *refs][:3] if base else [*refs, *st.refs][:4],
                   provider=image_provider, st=st)  # fmt: skip
    asset_id, row = _make(ctx, req, redo)
    if asset_id:
        src = _file(ctx.lib, asset_id)
        rel = f"images/cover{src.suffix}"
        (project.root / "images").mkdir(exist_ok=True)
        shutil.copyfile(src, project.root / rel)
        (project.root / "cover.txt").write_text(rel + "\n")
        project.drop("assembled")
    return {"cover": row, "characters": sheets, "style_lock": st.lock,
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in [*sheets, row] if r.get("state") != "exists"), 4)}


def _cast(ctx: Ctx) -> dict[str, Any]:
    project = ctx.project
    return {c.id: c for c in project.load("cast").characters} if project.has("cast") else {}  # type: ignore[attr-defined]


def characters(ctx: Ctx, *, redo: bool = False, image_provider: str = "auto",
               st: Style | None = None) -> list[dict[str, Any]]:  # fmt: skip
    project, slug = ctx.project, ctx.config.slug
    st = st or style(ctx)
    out = []
    for c in _cast(ctx).values():
        req = _request(ctx, key(slug, "char", c.id), character_prompt(ctx, c, st), aspect="1:1", name=f"{slug}_{c.id}",
                       refs=st.refs, provider=image_provider, st=st)  # fmt: skip
        asset_id, row = _make(ctx, req, redo)
        if asset_id:
            src = _file(ctx.lib, asset_id)
            (project.root / "images").mkdir(exist_ok=True)
            shutil.copyfile(src, project.root / "images" / f"char-{c.id}{src.suffix}")
        out.append({"character": c.id, **row})
    return out


def places(ctx: Ctx, *, redo: bool = False, image_provider: str = "auto", st: Style | None = None) -> list[dict[str, Any]]:
    project, slug = ctx.project, ctx.config.slug
    st = st or style(ctx)
    out = []
    for p in (project.load("cast").places if project.has("cast") else []):  # type: ignore[attr-defined]
        req = _request(ctx, key(slug, "place", p.id), place_prompt(st, p), aspect=ASPECT, name=f"{slug}_place_{p.id}",
                       refs=st.refs, provider=image_provider, st=st)  # fmt: skip
        asset_id, row = _make(ctx, req, redo)
        if asset_id:
            src = _file(ctx.lib, asset_id)
            (project.root / "images").mkdir(exist_ok=True)
            shutil.copyfile(src, project.root / "images" / f"place-{p.id}{src.suffix}")
        out.append({"place": p.id, **row})
    return out


def paint(ctx: Ctx, *, pages: list[int] | None = None, redo: bool = False, image_provider: str = "auto") -> dict[str, Any]:
    """Paint the pages (all, or the numbers given). Character sheets and place plates are made first when missing."""
    project, config = ctx.project, ctx.config
    if config.keeps_art:
        raise InvalidInputError("An imported book already has its art")
    draft: PageDraft = project.load("pages")  # type: ignore[assignment]
    if not all(p.illustration for p in draft.pages):
        raise InvalidInputError("Write the illustration briefs first (`book brief`)")
    cast, st = _cast(ctx), style(ctx)
    sheets = characters(ctx, image_provider=image_provider, st=st)
    plates = places(ctx, image_provider=image_provider, st=st)
    ref_of = {s["character"]: s["asset_id"] for s in sheets if s.get("asset_id")}
    plate_of = {p["place"]: p["asset_id"] for p in plates if p.get("asset_id")}
    rows: list[dict[str, Any]] = []
    blocked: dict[str, Any] | None = None
    prev: tuple[str, str | None] = ("", None)  # (place, asset id) of the page before
    for page in draft.pages:
        place = page.illustration.place if page.illustration else ""  # type: ignore[union-attr]
        if pages and page.n not in pages:
            prev = (place, by_key(ctx.lib, _request(ctx, key(config.slug, "page", page.n), "page lookup", aspect=ASPECT, name="lookup",
                                                    refs=[], provider=image_provider)))  # fmt: skip
            continue
        if blocked:
            rows.append({"page": page.n, "state": "skipped", "reason": blocked.get("message")})
            continue
        sheet_refs = [ref_of[c] for c in page.illustration.characters if c in ref_of][:3]  # type: ignore[union-attr]
        if place and prev[0] == place and prev[1]:
            base, refs = "page", [prev[1], *sheet_refs]
        elif place in plate_of:
            base, refs = "place", [plate_of[place], *sheet_refs]
        else:  # no place: the style's own pictures carry the look (the first is edited, so never the style refs)
            base, refs = "", [*sheet_refs, *st.refs][:4]
        req = _request(ctx, key(config.slug, "page", page.n), page_prompt(ctx, page, cast, st, base), aspect=ASPECT,
                       name=f"{config.slug}_p{page.n:02d}", refs=refs, provider=image_provider, st=st)  # fmt: skip
        try:
            asset_id, row = _make(ctx, req, redo)
        except AssetForgeError as exc:
            rows.append({"page": page.n, "state": "failed", "error": exc.to_dict()})
            if getattr(exc, "kind", None) in ("auth", "not_configured", "quota"):
                blocked = exc.to_dict()
            continue
        if asset_id:
            src = _file(ctx.lib, asset_id)
            rel = f"images/p{page.n:02d}{src.suffix}"
            (project.root / "images").mkdir(exist_ok=True)
            shutil.copyfile(src, project.root / rel)
            page.image = rel
        rows.append({"page": page.n, "place": place, "base": base, **row})
        prev = (place, asset_id)
    _save_pages(ctx, draft)
    made = [r for r in rows if r.get("asset_id")]
    return {"characters": sheets, "places": plates, "pages": rows, "painted": len(made), "style_lock": st.lock,
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in [*sheets, *plates, *rows] if r.get("state") != "exists"), 4)}


def _save_pages(ctx: Ctx, draft: PageDraft) -> None:
    """Art and tap spots change only the pages' pictures: keep every earlier stage, re-assemble after."""
    ctx.project.save("pages", draft)
    ctx.project.drop("assembled")


# ---------------------------------------------------------------------- tap spots


class Spot(BaseModel):
    id: str = Field(description="The target id, exactly as given")
    box: list[float] = Field(description="[centre x, centre y, width, height] as fractions of the picture (0..1)")


class Spots(BaseModel):
    spots: list[Spot]


SPOT_SYSTEM = ("You place tap targets on a children's picture-book illustration. Look at the picture and give, for each "
               "target, the box that tightly covers that thing as it appears in the picture. Fractions of the picture: "
               "x from the left edge, y from the top. If there are several of one thing, give one box per thing.")  # fmt: skip


def offline_spots(prompt: Any) -> dict[str, Any]:
    """The fake provider's answer: targets spread across the middle of the picture (tests replace it)."""
    text = getattr(prompt, "prompt", str(prompt))
    ids = [line.split("id=")[1].split()[0] for line in text.splitlines() if "id=" in line]
    n = max(len(ids), 1)
    return {"spots": [{"id": i, "box": [round((k + 1) / (n + 1), 3), 0.5, 0.18, 0.22]} for k, i in enumerate(ids)]}


MIN_SPOT = (0.08, 0.12)


def _clamp(box: list[float]) -> list[float]:
    cx, cy, w, h = (list(box) + [0.5, 0.5, 0.2, 0.2])[:4]
    # At least 48 pt for small fingers on a phone held sideways (about 844 × 390 pt): 8% of the width, 12% of the height.
    w, h = min(max(w, MIN_SPOT[0]), 1), min(max(h, MIN_SPOT[1]), 1)
    return [round(min(max(cx, w / 2), 1 - w / 2), 4), round(min(max(cy, h / 2), 1 - h / 2), 4), round(w, 4), round(h, 4)]


def spots(ctx: Ctx, *, redo: bool = False) -> dict[str, Any]:
    """Suggest a box for every target that has none (or every target with `redo`), by looking at the page's art."""
    from assetforge.book.steps import _ask_vision

    project = ctx.project
    draft: PageDraft = project.load("pages")  # type: ignore[assignment]
    rows = []
    for page in draft.pages:
        wanted = []  # (target id, label, count) for each target to place; several of one thing get id-1, id-2…
        for it in page.interactions:
            for t in it.targets:
                if t.box is None or redo:
                    wanted.append(t)
        if not wanted:
            continue
        if not page.image or not (project.root / page.image).is_file():
            rows.append({"page": page.n, "state": "skipped", "reason": "no art yet"})
            continue
        lines = "\n".join(f"- id={t.id} : {t.label}" + (f" (there are {t.count}; give the box around all of them)"
                                                         if t.count > 1 else "") for t in wanted)  # fmt: skip
        prompt = (f"Page {page.n}. The words: {' '.join(page.text)}\n\nPlace these targets:\n{lines}\n\nReturn one spot per id.")
        answer: Spots = _ask_vision(ctx, f"spots.p{page.n}", prompt, Spots, offline_spots, [project.root / page.image],
                                    SPOT_SYSTEM)  # fmt: skip
        got = {s.id: _clamp(s.box) for s in answer.spots}
        placed = 0
        for t in wanted:
            if t.id in got:
                t.box = got[t.id]
                placed += 1
        rows.append({"page": page.n, "placed": placed, "asked": len(wanted)})
    _save_pages(ctx, draft)
    return {"pages": rows, "placed": sum(r.get("placed", 0) for r in rows)}
