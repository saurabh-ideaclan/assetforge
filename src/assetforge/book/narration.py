"""A picture book's narration: the performance script (`narration.json`), its checks, and its takes.

The words the child reads never change. The script holds, per page, one line per text line: the same words, at most a
couple of vocal tags from the allowlist (`<giggle>`) and a `style` (how to say it). The checker strips the tags and
requires the words to equal the page's text exactly. One request per page (one part per line) keeps the page's
prosody connected; its fingerprint names the take, so a new voice or a new style makes a new take and never
overwrites an approved one. A person approves each page's take; `assemble` puts the approved take in `Page.narration`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field

from assetforge.book.models import Strict
from assetforge.book.project import BookProject
from assetforge.errors import InvalidInputError, NotFoundError
from assetforge.story.project import write_atomic
from assetforge.tts import batches
from assetforge.tts import voices as V

if TYPE_CHECKING:
    from assetforge.book.steps import Ctx
    from assetforge.core.catalog import Library

FILE = "narration.json"
DEFAULT_STYLE = "warm picture-book read-aloud for a young child, unhurried"


class Line(Strict):
    text: str = Field(description="The line's words exactly as printed, plus optional <tags>")
    style: str = Field("", description="How to say it: delivery, emotion, pace (who speaks, if a character)")
    care_ok: bool = Field(False, description="A person approved a 'care' tag on this line")


class PageScript(Strict):
    n: int = Field(ge=0, description="0 is the title, read on the cover")
    lines: list[Line]


class Narration(Strict):
    voice: str
    model: str = V.DEFAULT_MODEL
    base_style: str = DEFAULT_STYLE
    reason: str = Field("", description="Why this voice fits the book")
    pages: list[PageScript] = Field(default_factory=list)
    approved: dict[str, str] = Field(default_factory=dict, description="page number → approved take key")
    edited: list[int] = Field(default_factory=list, description="Pages a person edited: a new AI draft keeps them")


class DraftPage(Strict):
    n: int
    lines: list[Line]


class NarrationDraft(Strict):
    """What the narration director returns."""

    voice: str = Field(description="One voice from the locked cast")
    reason: str = Field(description="One line: why this voice fits this book's mood")
    base_style: str = Field(description="The book-wide delivery, e.g. 'warm, unhurried read-aloud'")
    pages: list[DraftPage]


# ---------------------------------------------------------------------- file


def path(project: BookProject) -> Path:
    return project.root / FILE


def load(project: BookProject) -> Narration | None:
    p = path(project)
    if not p.exists():
        return None
    try:
        return _with_title(project, Narration.model_validate_json(p.read_text()))
    except ValueError as exc:
        raise InvalidInputError(f"{p} is not a valid narration script: {exc}") from exc


def _with_title(project: BookProject, narration: Narration) -> Narration:
    """Scripts made before the title was read get it as page 0, read plainly."""
    if not any(p.n == 0 for p in narration.pages):
        narration.pages.insert(0, PageScript(n=0, lines=[Line(text=project.config.title)]))
    return narration


def save(project: BookProject, narration: Narration) -> None:
    write_atomic(path(project), narration.model_dump_json(indent=2) + "\n")


def require(project: BookProject) -> Narration:
    n = load(project)
    if n is None:
        raise NotFoundError("This book has no narration script yet", hint="Run `assetforge book narrate`")
    return n


def _pages(project: BookProject) -> dict[int, list[str]]:
    if not project.has("pages"):
        raise NotFoundError("The book has no words yet")
    return {0: [project.config.title], **{p.n: list(p.text) for p in project.load("pages").pages}}  # type: ignore[attr-defined]


# ---------------------------------------------------------------------- checks


def norm(s: str) -> str:
    s = s.translate(str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "—": "-", "–": "-"}))
    return re.sub(r"\s+", " ", s).strip()


def spoken(text: str) -> str:
    return norm(V.TAG.sub(" ", text))


def check(project: BookProject, narration: Narration | None = None, home: Path | None = None) -> list[dict[str, str]]:
    narration = narration or require(project)
    issues: list[dict[str, str]] = []

    def add(level: str, where: str, message: str) -> None:
        issues.append({"level": level, "where": where, "message": message})

    if home is not None:
        locked = [e["voice"] for e in V.cast(home)]
        if locked and narration.voice not in locked:
            add("error", "voice", f"{narration.voice} is not in the locked cast ({', '.join(locked)})")
    try:
        V.voice_name(narration.voice)
    except InvalidInputError:
        add("error", "voice", f"Unknown voice {narration.voice}")
    if narration.model not in V.MODELS:
        add("error", "model", f"Unknown model {narration.model}")
    text = _pages(project)
    script = {p.n: p for p in narration.pages}
    for n, lines in sorted(text.items()):
        where = f"page {n}" if n else "title"
        page = script.get(n)
        if page is None:
            add("error", where, "No script for this page")
            continue
        if len(page.lines) != len(lines):
            add("error", where, f"{len(page.lines)} script lines for {len(lines)} printed lines")
            continue
        tags = 0
        for i, (line, printed) in enumerate(zip(page.lines, lines, strict=True), 1):
            at = f"{where}, line {i}"
            if spoken(line.text) != norm(printed):
                add("error", at, f"The words differ from the book: {spoken(line.text)!r} vs {norm(printed)!r}")
            if re.search(r"\[[a-z ]+\]", line.text, re.I):
                add("error", at, "Square-bracket tags are the old style: use <tag>")
            for tag in (t.strip().lower() for t in V.TAG.findall(line.text)):
                tags += 1
                if tag in V.NEVER_TAGS:
                    add("error", at, f"<{tag}> is never used in Fablewood books")
                elif tag in V.CARE_TAGS and not line.care_ok:
                    add("error", at, f"<{tag}> needs a person's approval (tick 'approved' on this line)")
                elif tag not in V.FREE_TAGS | V.CARE_TAGS:
                    add("error", at, f"<{tag}> is not a known tag")
        if tags > V.MAX_TAGS_PER_PAGE:
            add("error", where, f"{tags} tags: at most {V.MAX_TAGS_PER_PAGE} a page")
    for n in script:
        if n not in text:
            add("error", f"page {n}", "Script for a page the book doesn't have")
    return issues


def _ok(issues: list[dict[str, str]]) -> None:
    errors = [i for i in issues if i["level"] == "error"]
    if errors:
        raise InvalidInputError(f"The narration script has {len(errors)} problem(s): {errors[0]['where']}: {errors[0]['message']}",
                                issues=errors)  # fmt: skip


# ---------------------------------------------------------------------- the AI draft (styles, sparse tags, the voice)


def _prompt(project: BookProject, text: dict[int, list[str]], cast: list[dict[str, Any]]) -> str:
    config = project.config
    concept = project.load("concept") if project.has("concept") else None
    pages = "\n".join(("Page 0 (the title, read on the cover)" if n == 0 else f"Page {n}") + ":\n" + "\n".join(f"  {i}. {line}" for i, line in enumerate(lines, 1))
                      for n, lines in sorted(text.items()))  # fmt: skip
    voices = "\n".join(f"- {e['voice']} ({e['descriptor']}, {e['role']}): fits {', '.join(e['fits']) or 'any'}"
                       for e in cast)  # fmt: skip
    return "\n".join([
        f"Direct the narration of the picture book \"{config.title}\" (ages {config.age}).",
        f"Tone: {concept.tone}. Heart: {concept.heart}." if concept else "Read the words to judge the mood.",  # type: ignore[attr-defined]
        "", "Choose ONE narrator voice from this locked cast, the one whose 'fits' best matches the book's mood:", voices,
        "", "Then, for every page and every numbered line, return the line and a short `style`: how to say it "
        "(emotion, pace, volume). When a character speaks, start the style with their name, e.g. 'Little Bee: small and worried'.",
        "Rules:",
        "- Copy every line's words EXACTLY: same words, same punctuation. Never add stage directions to the text.",
        f"- You MAY add a vocal tag in angle brackets only where the sentence itself names or plainly implies that sound "
        f"(\"began to laugh\" → <giggle>, a pause before a punchline → <short pause>). Allowed: {', '.join(sorted(V.FREE_TAGS))}.",
        "- Most pages get no tag. At most one tag every two or three pages, never more than 2 on a page.",
        "- base_style is the book-wide delivery for a young child.",
        "", "The pages:", pages,
    ])


def _offline(text: dict[int, list[str]], cast: list[dict[str, Any]]) -> Any:
    def build(_: Any) -> dict[str, Any]:
        first = cast[0] if cast else {"voice": "Sulafat", "base_style": DEFAULT_STYLE}
        return {"voice": first["voice"], "reason": "offline draft: the first locked voice",
                "base_style": first.get("base_style") or DEFAULT_STYLE,
                "pages": [{"n": n, "lines": [{"text": t, "style": "warm"} for t in lines]} for n, lines in text.items()]}  # fmt: skip

    return build


def _clean(text: str, printed: str) -> str:
    """The draft's line if it keeps the printed words; tags outside the allowlist are dropped."""
    kept = V.TAG.sub(lambda m: m.group(0) if m.group(1).strip().lower() in V.FREE_TAGS else "", text)
    kept = re.sub(r"\s{2,}", " ", kept).strip()
    return kept if spoken(kept) == norm(printed) else printed


def draft(ctx: Ctx, *, keep_edited: bool = True) -> Narration:
    """Ask the narration director for a script and a voice from the locked cast; save it as narration.json."""
    from assetforge.book.steps import _ask

    project = ctx.project
    text = _pages(project)
    cast = V.cast(ctx.lib.paths.home)
    if not cast:
        raise NotFoundError("No voice cast is locked yet", hint="Run `assetforge tts cast --file voice_locks.yaml`")
    got: NarrationDraft = _ask(ctx, "narration", _prompt(project, text, cast), NarrationDraft, _offline(text, cast))
    names = {e["voice"]: e for e in cast}
    voice = next((v for v in names if v.lower() == got.voice.strip().lower()), None)
    reason = got.reason
    if voice is None:
        voice, reason = cast[0]["voice"], f"{got.voice} is not in the cast; using {cast[0]['voice']}"
    drafted = {p.n: p for p in got.pages}
    old = load(project)
    kept = {p.n: p for p in old.pages} if old and keep_edited else {}
    pages = []
    for n, printed in sorted(text.items()):
        if n in kept and n in (old.edited if old else []) and len(kept[n].lines) == len(printed):
            pages.append(kept[n])
            continue
        lines = drafted[n].lines if n in drafted and len(drafted[n].lines) == len(printed) else []
        out = [Line(text=_clean(lines[i].text, t) if lines else t, style=lines[i].style if lines else "")
               for i, t in enumerate(printed)]  # fmt: skip
        while sum(len(V.TAG.findall(line.text)) for line in out) > V.MAX_TAGS_PER_PAGE:  # keep the first two
            last = max(i for i, line in enumerate(out) if V.TAG.search(line.text))
            out[last] = Line(text=printed[last], style=out[last].style)
        pages.append(PageScript(n=n, lines=out))
    narration = Narration(voice=voice, model=old.model if old else V.DEFAULT_MODEL,
                          base_style=got.base_style.strip() or names[voice]["base_style"] or DEFAULT_STYLE,
                          reason=reason, pages=pages, approved=old.approved if old else {},
                          edited=[n for n in (old.edited if old else []) if n in kept])  # fmt: skip
    _ok(check(project, narration, ctx.lib.paths.home))
    save(project, narration)
    return narration


def save_edit(project: BookProject, data: dict[str, Any], home: Path) -> Narration:
    """A person's edit of the script (pages they changed are remembered, so a new AI draft keeps them)."""
    old = load(project)
    new = _with_title(project, Narration.model_validate(data))
    if old:
        before = {p.n: p for p in old.pages}
        changed = {p.n for p in new.pages if before.get(p.n) != p}
        new.edited = sorted(set(old.edited) | changed)
        new.approved = old.approved
    _ok(check(project, new, home))
    save(project, new)
    return new


def set_voice(project: BookProject, voice: str, home: Path) -> Narration:
    narration = require(project)
    locked = V.cast(home)
    entry = V.require_in_cast(home, voice) if locked else {"voice": V.voice_name(voice), "base_style": ""}
    old_entry = next((e for e in locked if e["voice"] == narration.voice), None)
    if entry["base_style"] and (not narration.base_style or (old_entry and narration.base_style == old_entry["base_style"])):
        narration.base_style = entry["base_style"]  # follow the new voice unless a person wrote their own
    narration.voice = entry["voice"]
    narration.reason = "chosen by a person"
    save(project, narration)
    return narration


# ---------------------------------------------------------------------- takes


def request(lines: list[Line], voice: str, base: str) -> dict[str, Any]:
    return {"contents": [{"role": "user", "parts": [
        {"text": line.text, "speechMetadata": {"style": f"{line.style}; {base}" if line.style else base}} for line in lines]}],
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}  # fmt: skip


def take_items(project: BookProject, bid: str, narration: Narration, pages: list[int] | None = None,
               voice: str | None = None, folder: str | None = None) -> list[dict[str, Any]]:
    """One ledger item per page: its request, fingerprint and the WAV it becomes."""
    voice = voice or narration.voice
    out = []
    for page in narration.pages:
        if pages and page.n not in pages:
            continue
        req = request(page.lines, voice, narration.base_style)
        key = batches.fingerprint(narration.model, voice, req)
        name = f"p{page.n:02d}-{voice}.wav" if folder else f"p{page.n:02d}-{key[:8]}.wav"
        target = project.root / "audio" / (folder or voice.lower()) / name
        out.append({"key": key, "book": bid, "page": page.n, "voice": voice, "model": narration.model, "request": req,
                    "target": str(target), "words": sum(len(spoken(line.text).split()) for line in page.lines)})  # fmt: skip
    return out


def make(lib: Library, project: BookProject, bid: str, *, pages: list[int] | None = None, now: bool = False,
         max_cost: float | None = None) -> dict[str, Any]:
    """Queue the current takes and send them: one batch (default) or one-off calls (`now`, twice the price)."""
    narration = require(project)
    _ok(check(project, narration, lib.paths.home))
    its = take_items(project, bid, narration, pages)
    queued = batches.enqueue(lib, its)
    out: dict[str, Any] = {**queued, "batch": None, "spoken": []}
    keys = queued["queued"]
    if not keys:
        return out
    project_name = project.config.asset_project
    if now:
        out["spoken"] = [batches.speak_now(lib, k, project=project_name, max_cost=max_cost)["key"] for k in keys]
    else:
        out["batch"] = batches.submit(lib, model=narration.model, keys=keys, project=project_name, max_cost=max_cost)
    return out


def _script_or_plain(project: BookProject, voice: str) -> Narration:
    """The book's script, or its printed words read plainly when no script is drafted yet (for auditions)."""
    return load(project) or Narration(voice=voice, pages=[PageScript(n=n, lines=[Line(text=t) for t in lines])
                                                          for n, lines in sorted(_pages(project).items())])  # fmt: skip


def audition(lib: Library, project: BookProject, bid: str, *, page: int, voices: list[str]) -> dict[str, Any]:
    """The same page in several voices, as one batch, into audio/_audition/."""
    narration = _script_or_plain(project, V.voice_name(voices[0]))
    its = [it for v in voices for it in take_items(project, bid, narration, [page], voice=V.voice_name(v), folder="_audition")]
    queued = batches.enqueue(lib, its)
    batch = batches.submit(lib, model=narration.model, keys=queued["queued"], project=project.config.asset_project) \
        if queued["queued"] else None
    return {**queued, "batch": batch}


def auditions(lib: Library, project: BookProject, bid: str, *, page: int = 1) -> dict[str, Any]:
    """Every locked voice reading one page: its take if made (ready), waiting in a batch, failed, or not made (none)."""
    cast = V.cast(lib.paths.home)
    if not cast or page not in _pages(project):
        return {"page": page, "takes": [], "each_usd": 0.0}
    narration = _script_or_plain(project, cast[0]["voice"])
    its = [it for v in cast for it in take_items(project, bid, narration, [page], voice=v["voice"], folder="_audition")]
    rows = {r["key"]: r for r in batches.items(lib, keys=[i["key"] for i in its])}
    takes = []
    for it in its:
        row, target = rows.get(it["key"]), Path(it["target"])
        made = target.is_file()
        state = "ready" if made else row["status"] if row and row["status"] != "succeeded" else "none"
        takes.append({"voice": it["voice"], "state": state, "audio": str(target.relative_to(project.root)) if made else None,
                      "error": (row or {}).get("error") if state == "failed" else None})  # fmt: skip
    each = batches.estimate(lib, narration.model, "batch", [its[0]["words"]]) if its else 0.0
    return {"page": page, "takes": takes, "each_usd": each}


def estimate(lib: Library, project: BookProject, bid: str, *, pages: list[int] | None = None) -> dict[str, Any]:
    narration = require(project)
    its = take_items(project, bid, narration, pages)
    done = {i["key"] for i in batches.items(lib, keys=[i["key"] for i in its])
            if i["status"] == "succeeded" and Path(i["target"]).is_file()}  # fmt: skip
    todo = [i for i in its if i["key"] not in done]
    words = [i["words"] for i in todo]
    return {"pages": len(todo), "batch_usd": batches.estimate(lib, narration.model, "batch", words),
            "now_usd": batches.estimate(lib, narration.model, "standard", words)}  # fmt: skip


def pages_status(lib: Library, project: BookProject, bid: str) -> list[dict[str, Any]]:
    """Every page: its printed words, script, current take and state (draft|queued|in_batch|ready|failed|approved)."""
    narration = load(project)
    text = _pages(project)
    if narration is None:
        return [{"n": n, "text": lines, "state": "no script"} for n, lines in sorted(text.items())]
    its = {i["page"]: i for i in take_items(project, bid, narration)}
    rows = {r["key"]: r for r in batches.items(lib, keys=[i["key"] for i in its.values()] + list(narration.approved.values()))}
    out = []
    for page in narration.pages:
        it = its[page.n]
        row = rows.get(it["key"])
        state = row["status"] if row else "draft"
        if state == "succeeded":
            state = "ready" if Path(row["target"]).is_file() else "draft"
        approved_key = narration.approved.get(str(page.n))
        approved_row = rows.get(approved_key) if approved_key else None
        if approved_key == it["key"] and state == "ready":
            state = "approved"
        current = row if row and Path(row["target"]).is_file() else None
        out.append({"n": page.n, "text": text.get(page.n, []), "lines": [line.model_dump() for line in page.lines],
                    "key": it["key"], "state": state, "error": row["error"] if row and state in ("queued", "failed") else None,
                    "attempts": row["attempts"] if row else 0,
                    "audio": _rel(project, current["target"]) if current else None,
                    "seconds": current["seconds"] if current else None,
                    "approved": _rel(project, approved_row["target"]) if approved_row and Path(approved_row["target"]).is_file() else None,
                    "approved_voice": approved_row["voice"] if approved_row else None,
                    "edited": page.n in narration.edited})  # fmt: skip
    return out


def _rel(project: BookProject, target: str) -> str:
    return str(Path(target).resolve().relative_to(project.root))


def approve(lib: Library, project: BookProject, bid: str, page: int, *, approved: bool = True) -> Narration:
    narration = require(project)
    if not approved:
        narration.approved.pop(str(page), None)
        save(project, narration)
        return narration
    it = next((i for i in take_items(project, bid, narration, [page])), None)
    if it is None:
        raise NotFoundError(f"No page {page} in the script")
    row = next(iter(batches.items(lib, keys=[it["key"]])), None)
    if not row or row["status"] != "succeeded" or not Path(row["target"]).is_file():
        raise InvalidInputError(f"Page {page} has no finished take to approve yet")
    deliver(Path(row["target"]))
    narration.approved[str(page)] = it["key"]
    save(project, narration)
    return narration


def deliver(wav: Path) -> Path:
    """The delivery copy the reader plays: loudness-matched (-18 LUFS, peaks under -1 dB), AAC when ffmpeg exists."""
    from assetforge.audio import codecs, loudness

    m4a = wav.with_suffix(".m4a")
    if m4a.exists() or not codecs.can_encode("m4a"):
        return m4a if m4a.exists() else wav
    data, sr = codecs.read_audio(wav, always_2d=False)
    lufs = loudness.integrated_loudness(data, sr)
    gain = 10 ** ((-18.0 - lufs) / 20) if lufs > -70 else 1.0
    peak = float(abs(data).max()) * gain or 1.0
    gain *= min(1.0, 10 ** (-1 / 20) / peak)
    codecs.write_m4a(data * gain, sr, m4a)
    return m4a


def approved_paths(project: BookProject, lib: Library | None = None) -> dict[int, str]:
    """Page → the approved take the reader plays (relative to the book folder): the delivery copy if it exists."""
    narration = load(project)
    if not narration or not narration.approved:
        return {}
    out = {}
    for page, key in narration.approved.items():
        for f in (project.root / "audio").glob(f"*/p{int(page):02d}-{key[:8]}.*"):
            if f.suffix == ".m4a" or (f.suffix == ".wav" and int(page) not in out):
                out[int(page)] = str(f.relative_to(project.root))
    return out


def summary(lib: Library, project: BookProject, bid: str) -> dict[str, Any]:
    narration = load(project)
    pages = pages_status(lib, project, bid)
    states = [p["state"] for p in pages]
    return {"script": narration.model_dump(mode="json") if narration else None,
            "issues": check(project, narration, lib.paths.home) if narration else [],
            "pages": pages, "counts": {s: states.count(s) for s in set(states)},
            "estimate": estimate(lib, project, bid) if narration else None,
            "cast": V.cast(lib.paths.home), "cast_file": str(V.cast_file(lib.paths.home) or ""),
            "voices": [{"voice": v, "descriptor": d} for v, d in V.VOICES.items()], "models": list(V.MODELS),
            "batches": [b for b in batches.batches(lib, limit=200) if set(b["keys"]) & {p.get("key") for p in pages}][:10]}  # fmt: skip

