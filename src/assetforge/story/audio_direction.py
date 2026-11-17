"""Audio direction per chapter: a plan of cues (ambience, music, sound events, accents, deliberate silence) tied to
the lines they belong to, with a purpose each; an editorial review against the story's audio profile; and the
step that writes the approved cues into the chapter as nodes the player plays.

Workflow: `plan` (a model call that reads the written chapter, the sound profile and the catalog) → `review`
(deterministic rules: budgets per profile, silence, repetition, sync) → the operator approves, edits, replaces or
removes cues in the app → `apply` writes `ambience`/`music`/`sfx` nodes (marked with `why`) into the scene →
`story/assets.py` makes or reuses the sounds (search-before-generate for SFX) → the player triggers them on the
exact line. Statuses come from the library: planned, needs_generation, generated, needs_review, approved.

Plans live in `audio/<scene>.json`.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from assetforge.core.util import utcnow
from assetforge.errors import InvalidInputError, NotFoundError
from assetforge.story.models import Condition, Id, Mood, Node, Scene, Strict, StoryConfig, World, core, weave
from assetforge.story.project import StoryProject, write_atomic

if TYPE_CHECKING:
    from assetforge.core.catalog import Library
    from assetforge.story.steps import Ctx

PROMPT_VERSION = 2
CueKind = Literal["ambience", "music", "intensity", "sfx", "accent", "silence", "stop"]
MOTIF = "motif:"  # an accent whose `what` is `motif:<character id>`: that person's short musical signature
CueStatus = Literal["planned", "needs_generation", "generated", "needs_review", "approved", "revision", "rejected"]
MOODS = [m for m in Mood.__args__ if m != "silence"]  # type: ignore[attr-defined]


class Cue(Strict):
    id: Id
    kind: CueKind
    what: str = Field(description="ambience: a catalog scene or the location id; music: a mood; intensity: 'music'; "
                                  "sfx/accent: a snake_case cue id, or motif:<character id> for that person's musical "
                                  "signature; stop: the looping cue to stop; silence: 'music'")  # fmt: skip
    intensity: int | None = Field(None, ge=0, le=100, description="music / intensity: the dramatic intensity from this "
                                  "line on (0 calm … 100 climax); it fills or thins the music, it is not loudness")  # fmt: skip
    text: str = Field("", description="What it sounds like (for synthesis), e.g. 'three slow wooden knocks on a thick door'")
    purpose: str = Field(description="Why this sound is here (narrative, emotional, environmental or interaction)")
    at: int = Field(description="Index of the chapter line it plays with (0 = before the first line)")
    loop: bool = Field(False, description="sfx: keeps playing until a `stop` cue names it")
    fade: float | None = Field(None, description="Transition seconds for music/ambience/stop")
    level: float | None = Field(None, description="0.1-1 relative level")
    when: list[Condition] = Field(default_factory=list, description="Only on paths where these hold (branch-aware audio)")
    status: CueStatus = "planned"
    note: str = ""


class StateBeat(Strict):
    """One step of the chapter's emotional timeline: the audio state the sound follows from this line on."""

    at: int = Field(description="The `i` of the line where this state begins")
    beat: str = Field(description="What happens, in a few words ('the seal is broken')")
    audience: str = Field(description="What the reader should feel or expect (it may differ from the protagonist: dread while she feels safe)")
    character: str = Field("", description="What the protagonist feels")
    intensity: int = Field(ge=0, le=100, description="Dramatic intensity 0-100 (energy of the drama, not loudness)")


class AudioPlan(Strict):
    scene: Id
    environment: str = Field("", description="Where we are, in a phrase")
    mood: str = Field("", description="The intended emotional state of the chapter")
    summary: str = Field("", description="The soundscape in 2-4 sentences, including where silence is used")
    timeline: list[StateBeat] = Field(default_factory=list, description="The emotional timeline the cues follow")
    cues: list[Cue] = Field(default_factory=list)
    reviewed: dict[str, Any] = Field(default_factory=dict)
    applied_at: str | None = None
    prompt_version: int = PROMPT_VERSION


class PlanAnswer(Strict):
    environment: str
    mood: str
    summary: str
    timeline: list[StateBeat] = Field(default_factory=list)
    cues: list[Cue]


# ---------------------------------------------------------------------- storage


def _path(project: StoryProject, scene_id: str):  # noqa: ANN202
    return project.root / "audio" / f"{scene_id}.json"


def load(project: StoryProject, scene_id: str) -> AudioPlan | None:
    path = _path(project, scene_id)
    if not path.exists():
        return None
    return AudioPlan(**json.loads(path.read_text()))


def save(project: StoryProject, plan: AudioPlan) -> None:
    write_atomic(_path(project, plan.scene), json.dumps(plan.model_dump(mode="json"), indent=2))


# ---------------------------------------------------------------------- the lines a plan points at


def lines(scene: Scene) -> list[dict[str, Any]]:
    """The chapter as numbered lines the planner and the panel both use (one entry per node, choices included)."""
    out = []
    for i, n in enumerate(scene.nodes):
        if n.kind in ("say", "narrate"):
            out.append({"i": i, "kind": n.kind, "who": n.speaker, "text": n.text or ""})
        elif n.kind == "choice":
            out.append({"i": i, "kind": "choice", "text": " / ".join(c.text for c in n.choices),
                        "sets": sorted({a.var for c in n.choices for a in c.set})})  # fmt: skip
        elif n.kind == "place":
            out.append({"i": i, "kind": "place", "text": f"→ {n.location} {n.time or ''} {n.text or ''}".strip()})
        elif n.kind in ("cg", "sfx", "music", "ambience"):
            out.append({"i": i, "kind": n.kind, "text": n.text or n.cue or n.music or n.ambience or "", "why": n.why})
    return out


def catalog(lib: Any = None) -> dict[str, Any]:
    from assetforge.audio.ambience.engine import scenes
    from assetforge.audio.recipes import RECIPES

    return {"sfx_recipes": {name: r.description for name, r in sorted(RECIPES.items())},
            "ambience_scenes": {s.name: s.description for s in scenes(lib).values()},
            "music_moods": MOODS,
            "sfx_presets": ["distant", "muffled", "huge", "heavy", "soft", "realistic", "spacious", "metallic"]}  # fmt: skip


# ---------------------------------------------------------------------- prompt


def staged_action(scene: Scene) -> dict[int, list[str]]:
    """What the acting and scene directors put on each line (by the index of the chapter's own line): a full-body
    performance, a move, an object shown, a stage effect, a light change, an illustration. The Sound Director plans
    against the same beats instead of scoring the text alone."""
    out: dict[int, list[str]] = {}
    i = 0
    for n in scene.nodes:
        if n.why:
            continue
        seen: list[str] = []
        if n.staged:
            if n.kind == "show" and n.character:
                seen.append(f"{n.character}: {(n.expression or '').replace('_', ' ')} {('· ' + n.move) if n.move else ''}".strip())
            elif n.kind == "prop" and n.prop:
                seen.append(f"object shown: {n.prop.replace('_', ' ')}")
            elif n.kind == "fx":
                seen += [f"stage {n.effect}"] if n.effect else []
                seen += [f"light {n.light}"] if n.light else []
            elif n.kind == "cg":
                seen.append("full-screen illustration")
            if seen:
                out.setdefault(i, []).extend(seen)
            continue
        if n.kind in ("say", "show", "hide") and (n.move or n.pose):
            who = n.speaker or n.character
            out.setdefault(i, []).append(f"{who}: {(n.pose or '').replace('_', ' ')} {n.move or ''}".strip())
        if n.kind == "cg":
            out.setdefault(i, []).append("full-screen illustration")
        i += 1
    return out


def staged_sounds(scene: Scene) -> dict[int, list[str]]:
    """Sounds the staging direction already plays (an object's click, ring or scratch), by the index of the chapter's
    own line they play with: the audio planner must not cue them a second time."""
    out: dict[int, list[str]] = {}
    i = 0
    for n in scene.nodes:
        if n.staged and n.kind == "sfx" and n.cue:
            out.setdefault(i, []).append(n.text or n.cue)
        elif not n.why and not n.staged:
            i += 1
    return out


def prompt(config: StoryConfig, world: World | None, scene: Scene, *, lib: Any = None, sound_plan: Any = None,
           number: int = 1, note: str = "", heard: dict[int, list[str]] | None = None,
           action: dict[int, list[str]] | None = None, people: list[dict[str, str]] | None = None) -> str:  # fmt: skip
    from assetforge.story import direction as creative
    from assetforge.story.prompts import bible

    d = config.direction or creative.CreativeDirection()
    cat = catalog(lib)
    numbered = [{k: v for k, v in ln.items() if k in ("i", "kind", "who", "text", "sets")} for ln in lines(scene)]
    for ln in numbered:
        if heard and ln["i"] in heard:
            ln["already_heard"] = heard[ln["i"]]
        if action and ln["i"] in action:
            ln["on_stage_now"] = action[ln["i"]]
    example = {"environment": "Protagonist's bedroom during heavy rain", "mood": "False safety, then betrayal",
               "summary": "Warm and safe while she trusts him; the warmth thins as he avoids her question; the letter cuts the "
                          "music to nothing; one fragile return while she takes it in; the chapter ends on a sound and silence.",
               "timeline": [
                   {"at": 0, "beat": "she waits for a friend", "audience": "comfort, a faint unease", "character": "safe", "intensity": 15},
                   {"at": 14, "beat": "he does not answer the question", "audience": "suspicion", "character": "puzzled", "intensity": 40},
                   {"at": 23, "beat": "she finds the letter", "audience": "dread", "character": "disbelief", "intensity": 85},
                   {"at": 27, "beat": "she understands", "audience": "grief with her", "character": "shock", "intensity": 30},
                   {"at": 38, "beat": "she decides; someone is at the door", "audience": "what now?", "character": "resolve", "intensity": 70}],
               "cues": [
                   {"id": "rain", "kind": "ambience", "what": "rain_light", "purpose": "the room and the night", "at": 0, "level": 0.5},
                   {"id": "warm", "kind": "music", "what": "calm", "intensity": 15, "purpose": "she believes she is safe", "at": 0, "fade": 4},
                   {"id": "thin", "kind": "intensity", "what": "music", "intensity": 40, "purpose": "the same tune, less sure of itself", "at": 14},
                   {"id": "his_theme", "kind": "accent", "what": "motif:marcus", "purpose": "his signature, as he lies", "at": 16},
                   {"id": "paper", "kind": "sfx", "what": "page_turn", "text": "one stiff sheet unfolded, close", "purpose": "the letter opens", "at": 23},
                   {"id": "cut", "kind": "silence", "what": "music", "purpose": "the truth lands in silence", "at": 23, "fade": 0.4},
                   {"id": "after", "kind": "music", "what": "sad", "intensity": 25, "purpose": "one fragile line while she takes it in", "at": 28, "fade": 5},
                   {"id": "resolve", "kind": "intensity", "what": "music", "intensity": 65, "purpose": "she decides", "at": 38},
                   {"id": "knock", "kind": "accent", "what": "knock", "text": "three slow knocks on the bedroom door", "purpose": "the cliffhanger", "at": 41},
                   {"id": "hush", "kind": "silence", "what": "music", "purpose": "the ending rings out, nothing follows it", "at": 41, "fade": 0.5}]}  # fmt: skip
    blocks = [
        bible(config, world),
        f"CATALOG (use only these names; `what` for sfx is a recipe name, for ambience a scene or the chapter's location id, "
        f"for music a mood):\n{json.dumps(cat, ensure_ascii=False, separators=(',', ':'))}",
        creative.audio_block(d),
        ("PEOPLE WITH A MUSICAL SIGNATURE (`accent` with `what`: `motif:<id>` plays that person's short motif):\n"
         + json.dumps(people, ensure_ascii=False, separators=(",", ":"))) if people else "",
        f"CHAPTER {number} · {scene.title} · location {scene.location} ({scene.time}) · planned music mood {scene.music}.\n"
        "LINES (the `at` of a cue is the `i` of the line it plays with; 0 = before the first line; `on_stage_now` is "
        "what the acting and scene directors put on that line: a full-body performance, a move, an object shown, a "
        "stage effect, a light change, an illustration):\n"
        + json.dumps(numbered, ensure_ascii=False, separators=(",", ":")),
        "You are the Sound Director of a staged dramatic production, working from the same beats as the story, acting "
        "and scene directors. Sound follows the story's emotional state and reinforces the acting; it is never a "
        "background playlist.\n"
        "1. READ THE CHAPTER FIRST and write its `timeline`: the 4 to 8 beats where the audience's state changes (what "
        "happens, what the reader should feel or expect, what the protagonist feels, intensity 0-100). The reader may "
        "be ahead of the protagonist: she can feel safe while the sound already doubts. Intensity is dramatic energy, "
        "not loudness: 0-15 calm, 16-30 curiosity, 31-50 conflict, 51-70 rising danger, 71-85 revelation, 86-100 "
        "climax, and the strongest moment is often silence.\n"
        "2. THREE LEVELS OF RESPONSE, so the sound adapts without constantly reacting. MINOR shift (the same scene "
        "grows uneasy, warms, tightens): keep the music and change its `intensity` (`kind: intensity`, what: music); "
        "the track's layers thin or fill, the tune stays. MAJOR change (the story turns, a new place, a new truth): a "
        "new `music` mood with a `fade` and an `intensity`. CRITICAL moment (the reveal, the betrayal, the verdict, "
        "the last line): `silence` (what: music), an `accent`, or both; at most two critical moments in a chapter, "
        "because a stinger at every surprise stops meaning anything.\n"
        "3. THE MUSIC IS ONE PALETTE: at most three music moods in the chapter, and never a new mood within 300 words "
        "of the last one; between them use `intensity` (as often as the timeline needs, but not twice within 100 "
        "words). A chapter of quiet talk may have music only at its start and its turn.\n"
        "4. FOLLOW THE ACTING. Where `on_stage_now` shows a body doing something that would be heard and that matters "
        "(someone drops to their knees, a palm strikes a table, a door is barred, the stage shakes), give it its sound "
        "on that line, described by material and distance; a stage `shake` or `flash` without a sound is half a beat. "
        "Not every gesture: a nod, a tilt, a step is silent. When someone freezes, thin the room instead.\n"
        "5. PLACE: one ambience at the start (the location id, or a catalog scene that fits better) and a new one "
        "after every `place` move; lower its `level` under the most important dialogue.\n"
        "6. MOTIFS: a person with a musical signature gets it at their first entrance in the story and on the moments "
        "they change the scene, at most twice a chapter each; it is the same short phrase every time, which is how the "
        "reader learns to hear them coming.\n"
        "7. HOOK AND ENDING. The first lines of a chapter establish the place in sound before the first word matters. "
        "The last beat gets intentional treatment: a decisive sound or a cut to silence on the final reveal, and "
        "nothing started after it; let it ring.\n"
        "8. THE READER SETS THE PACE and may sit on a line for a minute or skip ten: no cue may depend on timing, "
        "every cue belongs to a line, sounds that continue use `loop` and a `stop` cue, and `when` conditions tie a "
        "sound to the path a choice opened. sfx only where the line shows the thing happening, never because it is "
        "mentioned. Every cue has a `purpose`. Comfortable for an hour: no harsh hits under dialogue, no percussion "
        "under plain talk, and prefer silence over a cue you are unsure of.",
        "EXAMPLE OF THE SHAPE (another story):\n" + json.dumps(example, ensure_ascii=False, separators=(",", ":")),
    ]  # fmt: skip
    blocks = [b for b in blocks if b]
    if heard:
        blocks.append("`already_heard` on a line lists sounds the staging already plays there (an object shown on screen "
                      "with its click, ring or scratch). Never cue the same sound again on or beside that line; build the "
                      "rest of the soundscape around it.")  # fmt: skip
    if sound_plan is not None:
        blocks.append("The story's location sound plan already defines each location's ambience; name a different catalog "
                      "scene only when this chapter needs another sound there.")  # fmt: skip
    if note:
        blocks.append(f"REVISION NOTE: {note}")
    return "\n\n".join(blocks)


def offline_builder(scene: Scene) -> Any:
    """A deterministic plan for tests and demos: ambience first, an sfx on the first line that names a door, bell,
    knock or step, music at the first choice, silence near the end."""
    words = {"door": "door", "knock": "knock", "bell": "bell", "step": "footstep", "glass": "glass_break", "phone": "phone_ring"}

    def build(_: Any) -> dict[str, Any]:
        ls = lines(scene)
        cues: list[dict[str, Any]] = [{"id": "room", "kind": "ambience", "what": scene.location, "purpose": "establish the place", "at": 0, "level": 0.5}]
        for ln in ls:
            hit = next((v for k, v in words.items() if k in ln["text"].lower()), None)
            if hit and ln["kind"] in ("say", "narrate"):
                cues.append({"id": f"{hit}_1", "kind": "sfx", "what": hit, "text": f"a {hit.replace('_', ' ')}", "purpose": "the line shows it", "at": ln["i"]})
                break
        choice = next((ln for ln in ls if ln["kind"] == "choice"), None)
        if choice:
            cues.append({"id": "turn", "kind": "music", "what": "tense", "intensity": 60, "purpose": "the decision", "at": choice["i"], "fade": 3.0})
            cues.append({"id": "tighten", "kind": "intensity", "what": "music", "intensity": 75, "purpose": "the cost of it", "at": min(choice["i"] + 2, len(scene.nodes) - 1)})
            if choice.get("sets"):
                cues.append({"id": "aftermath", "kind": "sfx", "what": "cloth", "text": "a quiet rustle", "purpose": "only on the bold path",
                             "at": min(choice["i"] + 1, len(scene.nodes) - 1), "when": [{"var": choice["sets"][0], "op": ">=", "value": 1}]})  # fmt: skip
        if len(scene.nodes) > 4:
            cues.append({"id": "hush", "kind": "silence", "what": "music", "purpose": "let the ending land", "at": len(scene.nodes) - 2, "fade": 1.0})
        return {"environment": scene.location.replace("_", " "), "mood": scene.music, "summary": "Ambience, one event, music at the turn, silence at the end.", "cues": cues}
    return build


# ---------------------------------------------------------------------- planning


def plan(ctx: Ctx, scene_id: str, *, note: str = "") -> AudioPlan:
    from assetforge.story.steps import _ask

    project = ctx.project
    scene = project.load_scene(scene_id)
    if scene is None:
        raise NotFoundError(f"Chapter {scene_id!r} is not written yet")
    world = project.load("world") if project.has("world") else None
    sound_plan = project.load("sound") if project.has("sound") else None
    number = 1
    if project.has("outline"):
        from assetforge.story.progress import chapter_numbers

        number = chapter_numbers(project.load("outline")).get(scene_id, 1)
    bare = scene.model_copy(update={"nodes": core(scene.nodes)})  # plan from the story, not old cues or staging
    cast = project.load("cast") if project.has("cast") else None
    here = {n.speaker or n.character for n in bare.nodes if n.speaker or n.character}
    people = [{"id": c.id, "name": c.name, "role": c.role} for c in (cast.characters if cast else []) if c.id in here]

    def once(note: str, task: str) -> AudioPlan:
        text = prompt(ctx.config, world, bare, lib=ctx.lib, sound_plan=sound_plan, number=number, note=note,
                      heard=staged_sounds(scene), action=staged_action(scene), people=people if ctx.config.staging else None)
        answer: PlanAnswer = _ask(ctx, task, text, PlanAnswer, offline_builder(bare), fresh=bool(note))
        cleaned, notes = clean(answer, bare, ctx.lib, people={p["id"] for p in people})
        made = AudioPlan(scene=scene_id, environment=cleaned.environment, mood=cleaned.mood, summary=cleaned.summary,
                         timeline=sorted(cleaned.timeline, key=lambda t: t.at), cues=cleaned.cues)
        made.reviewed = review(made, bare, ctx.config)
        made.reviewed["cleaned"] = notes
        return made

    result = once(note, f"audio.{scene_id}")
    # The Sound Director's first answer is often too busy for a reader (three of five chapters in the first staged
    # story). One more round with what the review counted, kept only when it is calmer; never when the caller steers.
    busy = _busy(result)
    if busy and not note and ctx.config.staging:
        calmer = once(RESTRAINT.format(found=", ".join(busy)), f"audio.{scene_id}.calm")
        if len(_busy(calmer)) < len(busy):
            calmer.reviewed["calmed"] = busy
            result = calmer
    save(project, result)
    return result


BUSY = ("too_many_music", "too_many_sfx", "too_many_accent", "intensity_churn", "music_churn", "repeated_sound",
        "accent_spam", "motif_overused")
RESTRAINT = ("The last plan was too busy for a reader ({found}). Keep the timeline, but spend far less: at most 2 music "
             "cues in the chapter (one mood held and shaped by intensity is best), at most 4 intensity changes and never "
             "two within 300 words, at most 2 accents or motifs in total, at most 4 sfx and never the same sound twice. "
             "Silence at most twice.")


def _busy(plan_: AudioPlan) -> list[str]:
    return [i.get("code") for i in (plan_.reviewed or {}).get("issues", []) if i.get("code") in BUSY]


def clean(answer: PlanAnswer, scene: Scene, lib: Any = None, people: set[str] | None = None) -> tuple[PlanAnswer, list[str]]:
    """Drop cues that name things the catalog lacks, clamp indices and levels, de-duplicate ids."""
    cat = catalog(lib)
    notes: list[str] = []
    seen: set[str] = set()
    cues: list[Cue] = []
    n = len(scene.nodes)
    for c in answer.cues:
        cid = c.id
        k = 2
        while cid in seen:
            cid = f"{c.id}_{k}"
            k += 1
        seen.add(cid)
        c = c.model_copy(update={"id": cid, "at": max(0, min(n, c.at)), "level": None if c.level is None else max(0.1, min(1.0, c.level)),
                                 "fade": None if c.fade is None else max(0.05, min(12.0, c.fade))})  # fmt: skip
        if c.kind == "accent" and c.what.startswith(MOTIF):
            who = c.what[len(MOTIF):].strip()
            if who not in (people or set()):
                notes.append(f"{c.id}: no musical signature for {who!r}; dropped")
                continue
            cues.append(c.model_copy(update={"what": f"{MOTIF}{who}", "text": "", "loop": False}))
            continue
        if c.kind == "intensity":
            if c.intensity is None:
                notes.append(f"{c.id}: an intensity cue needs a value; dropped")
                continue
            cues.append(c.model_copy(update={"what": "music"}))
            continue
        if c.kind in ("sfx", "accent"):
            base = re.sub(r"[^a-z0-9_]", "_", c.what.lower())
            recipe = base if base in cat["sfx_recipes"] else next((r for r in cat["sfx_recipes"] if r in base or base in r), None)
            if recipe is None:
                notes.append(f"{c.id}: no recipe for {c.what!r}; kept as a described sound (search-before-generate)")
            else:
                c = c.model_copy(update={"what": recipe})
        elif c.kind == "ambience":
            here = scene.location  # the place in effect on that line (a `place` node moves the chapter)
            for node in scene.nodes[:c.at + 1]:
                if node.kind == "place" and node.location:
                    here = node.location
            reached = {scene.location} | {node.location for node in scene.nodes if node.kind == "place" and node.location}
            if c.what not in cat["ambience_scenes"] and c.what not in reached and c.what != "none":
                notes.append(f"{c.id}: unknown ambience {c.what!r} → the place on that line ({here})")
                c = c.model_copy(update={"what": here})
        elif c.kind == "music":
            if c.what not in MOODS:
                notes.append(f"{c.id}: unknown mood {c.what!r} dropped")
                continue
        elif c.kind == "silence":
            c = c.model_copy(update={"what": "music"})
        elif c.kind == "stop" and c.what not in {x.id for x in answer.cues if x.kind in ("sfx", "accent")}:
            notes.append(f"{c.id}: stop names no looping cue; dropped")
            continue
        cues.append(c)
    return answer.model_copy(update={"cues": cues}), notes


# ---------------------------------------------------------------------- editorial review (deterministic)


def review(plan_: AudioPlan, scene: Scene, config: StoryConfig) -> dict[str, Any]:
    """Rules a sound designer would check: budgets for the profile, an ambience at the start, no stinger spam,
    silence used, loops stopped, cues on lines that exist, repeated sounds."""
    from assetforge.story import direction as creative

    prefs = (config.direction or creative.CreativeDirection()).audio
    budgets = prefs.budgets()
    words = sum(len((n.text or "").split()) for n in scene.nodes if n.kind in ("say", "narrate")) or 1
    per_k = words / 1000
    issues: list[dict[str, str]] = []
    kinds = {k: [c for c in plan_.cues if c.kind == k] for k in ("ambience", "music", "intensity", "sfx", "accent", "silence", "stop")}
    motifs = [c for c in kinds["accent"] if c.what.startswith(MOTIF)]
    kinds["accent"] = [c for c in kinds["accent"] if not c.what.startswith(MOTIF)]

    def warn(code: str, message: str) -> None:
        issues.append({"level": "warning", "code": code, "message": message})

    if not any(c.at == 0 for c in kinds["ambience"]):
        warn("no_opening_ambience", "No ambience at the start: the reader should know where they are from the first line")
    for name, key in (("music", "music"), ("sfx", "sfx"), ("accent", "accent")):
        allowed = budgets[key] * per_k
        if len(kinds[name]) > max(1, round(allowed)):
            warn(f"too_many_{name}", f"{len(kinds[name])} {name} cues for ~{words} words; the {prefs.profile} profile allows about {max(1, round(allowed))}")
    if len(kinds["accent"]) > 2:
        warn("accent_spam", "More than two dramatic accents in a chapter; keep them for the critical moments")
    # the emotional timeline: sound that does not move with the story is a playlist
    if plan_.timeline:
        levels = [t.intensity for t in plan_.timeline]
        if max(levels) - min(levels) < 20:
            warn("flat_intensity", f"The timeline's intensity stays between {min(levels)} and {max(levels)}; a chapter that never rises or falls needs no direction")
        if (kinds["music"] or kinds["intensity"]) and not any(c.intensity is not None for c in kinds["music"] + kinds["intensity"]):
            warn("timeline_unused", "The music never follows the timeline: no cue carries an intensity")
    ups = sorted(c.at for c in kinds["intensity"])
    for a, b in zip(ups, ups[1:]):
        if sum(len((n.text or "").split()) for n in scene.nodes[a:b] if n.kind in ("say", "narrate")) < 100:
            warn("intensity_churn", f"intensity changes at lines {a} and {b} within 100 words; constant reacting distracts")
            break
    per_person: dict[str, int] = {}
    for c in motifs:
        per_person[c.what] = per_person.get(c.what, 0) + 1
    for what, n in per_person.items():
        if n > 2:
            warn("motif_overused", f"{what[len(MOTIF):]}'s motif plays {n} times; twice a chapter keeps it a signature")
    last = max((i for i, n in enumerate(scene.nodes) if n.kind in ("say", "narrate")), default=0)
    if last > 12 and not any(c.at >= last - 6 and c.kind in ("accent", "silence", "intensity", "music", "sfx") for c in plan_.cues):
        warn("flat_ending", "Nothing in the sound marks the chapter's last beat; the ending should land (a decisive sound or a cut to silence)")
    # music that changes every few hundred words never settles: the reader notices the music, not the scene
    moves = sorted(c.at for c in kinds["music"] + kinds["silence"])
    text_nodes = [n for n in scene.nodes if n.kind in ("say", "narrate")]
    for a, b in zip(moves, moves[1:]):
        between = sum(len((n.text or "").split()) for n in scene.nodes[a:b] if n.kind in ("say", "narrate"))
        if between < 300 and text_nodes:
            warn("music_churn", f"music changes at lines {a} and {b} only ~{between} words apart; let a cue settle for at least 300 words")
            break
    if not kinds["silence"] and (kinds["music"] or scene.music in ("tense", "dark", "eerie", "sad")) and prefs.silence != "low":
        warn("no_silence", "No deliberate silence: a tense or sad chapter usually has a moment stronger without music")
    looping = {c.id for c in kinds["sfx"] if c.loop}
    stopped = {c.what for c in kinds["stop"]}
    for cid in looping - stopped:
        warn("loop_never_stops", f"Looping sound {cid!r} is never stopped in this chapter")
    counts: dict[str, int] = {}
    for c in kinds["sfx"] + kinds["accent"]:
        counts[c.what] = counts.get(c.what, 0) + 1
    for what, n in counts.items():
        if n > 3:
            warn("repeated_sound", f"{what!r} plays {n} times; repetition wears thin")
    by_line: dict[int, int] = {}
    for c in plan_.cues:
        by_line[c.at] = by_line.get(c.at, 0) + 1
        if c.at > len(scene.nodes):
            warn("cue_off_end", f"{c.id} points past the last line")
        if c.kind in ("sfx", "accent") and 0 < c.at < len(scene.nodes):
            node = scene.nodes[c.at]
            if node.kind in ("say", "narrate") and not c.what.startswith(MOTIF) and c.what.split("_")[0] not in (node.text or "").lower() and not c.text:
                warn("sync_unclear", f"{c.id} ({c.what}) sits on a line that does not mention it; check it plays on the right beat")
    for at, n in by_line.items():
        if n > 2:
            warn("crowded_line", f"{n} cues on line {at}; sounds compete with each other and the text")
    for c in plan_.cues:
        if not c.purpose.strip():
            issues.append({"level": "error", "code": "no_purpose", "message": f"{c.id} has no purpose"})
    silent_ok = all(c.kind != "sfx" or not c.purpose.lower().startswith("plot") for c in plan_.cues)
    return {"ok": not any(i["level"] == "error" for i in issues), "issues": issues, "words": words,
            "budget": {k: round(v * per_k, 1) for k, v in budgets.items()}, "readable_without_sound": silent_ok,
            "counts": {k: len(v) for k, v in kinds.items()}}  # fmt: skip


# ---------------------------------------------------------------------- editing, statuses, apply


def update_cue(project: StoryProject, scene_id: str, cue_id: str, patch: dict[str, Any]) -> AudioPlan:
    plan_ = load(project, scene_id)
    if plan_ is None:
        raise NotFoundError(f"No audio plan for {scene_id}")
    cues = []
    found = False
    for c in plan_.cues:
        if c.id == cue_id:
            found = True
            c = Cue(**{**c.model_dump(), **{k: v for k, v in patch.items() if k in Cue.model_fields and k != "id"}})
        cues.append(c)
    if not found:
        raise NotFoundError(f"No cue {cue_id!r} in {scene_id}")
    plan_.cues = cues
    save(project, plan_)
    return plan_


def remove_cue(project: StoryProject, scene_id: str, cue_id: str) -> AudioPlan:
    plan_ = load(project, scene_id)
    if plan_ is None:
        raise NotFoundError(f"No audio plan for {scene_id}")
    plan_.cues = [c for c in plan_.cues if c.id != cue_id]
    save(project, plan_)
    return plan_


def add_cue(project: StoryProject, scene_id: str, cue: dict[str, Any]) -> AudioPlan:
    plan_ = load(project, scene_id) or AudioPlan(scene=scene_id)
    new = Cue(**cue)
    if any(c.id == new.id for c in plan_.cues):
        raise InvalidInputError(f"Cue {new.id!r} already exists")
    plan_.cues.append(new)
    save(project, plan_)
    return plan_


def asset_key(config: StoryConfig, scene: Scene, cue: Cue) -> str | None:
    from assetforge.story.assets import story_key

    slug = config.slug
    if cue.kind == "accent" and cue.what.startswith(MOTIF):
        return story_key(slug, "sfx", f"motif_{cue.what[len(MOTIF):]}")
    if cue.kind == "intensity":
        return None
    if cue.kind in ("sfx", "accent"):
        return story_key(slug, "sfx", cue.id if cue.text else cue.what)
    if cue.kind == "ambience":
        return None if cue.what == "none" else story_key(slug, "amb", cue.what)
    if cue.kind == "music":
        return story_key(slug, "music", cue.what)
    return None


def statuses(lib: Library, project: StoryProject, plan_: AudioPlan) -> list[dict[str, Any]]:
    """Each cue with its library status (needs_generation / generated / needs_review / approved) and preview id."""
    from assetforge.request import AssetRequest, by_key

    scene = project.load_scene(plan_.scene)
    config = project.config
    out = []
    for c in plan_.cues:
        key = asset_key(config, scene, c) if scene else None
        row: dict[str, Any] = {**c.model_dump(mode="json"), "asset_key": key, "asset": None, "library_status": None}
        if key:
            probe = AssetRequest(type="sfx", description="probe", project=config.asset_project, key=key)  # type: ignore[arg-type]
            aid = by_key(lib, probe)
            if aid:
                a = lib.get_asset(aid)
                row["asset"] = {"id": aid, "status": a.status.value, "variant_id": a.primary_variant.id if a.primary_variant else None,
                                "name": a.name, "duration_ms": (a.primary_variant.file.duration_ms if a.primary_variant and a.primary_variant.file else None)}  # fmt: skip
                row["library_status"] = "approved" if a.status.value == "approved" else "needs_review" if a.status.value == "candidate" else "revision"
                ms = row["asset"]["duration_ms"]
                if c.kind == "music" and ms and ms < 60000:
                    row["warning"] = f"a {ms / 1000:.0f} s loop repeats every {ms / 1000:.0f} s under a reader who may stay minutes: regenerate at 90 s or longer"
            else:
                row["library_status"] = "needs_generation"
        out.append(row)
    return out


def apply(project: StoryProject, scene_id: str, *, approved_only: bool = False) -> dict[str, Any]:
    """Write the plan's cues into the chapter as nodes (replacing cues applied earlier), so the player and the
    asset manifest see them. Cues keep their `why` so a re-plan can replace them cleanly."""
    from assetforge.story.steps import assemble

    plan_ = load(project, scene_id)
    scene = project.load_scene(scene_id)
    if plan_ is None or scene is None:
        raise NotFoundError(f"No audio plan or chapter for {scene_id}")
    body = core(scene.nodes)  # the chapter's own nodes: what the plan's `at` numbers count
    inserts: dict[int, list[Node]] = {}
    used = 0
    for c in plan_.cues:
        if c.status == "rejected" or (approved_only and c.status != "approved"):
            continue
        node = _node_for(project.config, scene, c)
        if node is None:
            continue
        inserts.setdefault(min(c.at, len(body)), []).append(node)
        used += 1
    out = weave(scene.nodes, inserts, own="why")  # earlier audio cues replaced; staging beats stay where they are
    out, adopted = _adopt_written_sounds(out)
    # an exit must stay last: move the exit node after any trailing cues
    exit_i = next((i for i, n in enumerate(out) if n.kind in ("jump", "ending", "branch") or (n.kind == "choice" and any(ch.goto for ch in n.choices))), None)
    if exit_i is not None and exit_i != len(out) - 1:
        node = out.pop(exit_i)
        out.append(node)
    project.save_scene(scene.model_copy(update={"nodes": out}))
    plan_.applied_at = utcnow()
    save(project, plan_)
    result = {"scene": scene_id, "applied": used, "adopted": adopted}
    if project.has("outline"):
        try:
            result.update(assemble(project))
        except Exception as exc:  # noqa: BLE001 - a half-written story may not assemble; the scene is still saved
            result["assemble_error"] = str(exc)
    return result


def _adopt_written_sounds(nodes: list[Node], reach: int = 2) -> tuple[list[Node], int]:
    """A chapter's writer often writes a sound line ("Three whistle blasts…") and the plan then cues the same sound
    beside it: both would play. Each planned one-shot sound is paired with the nearest written sound line within
    `reach` nodes (one each, nearest pairs first) and the PLANNED one is left out: the writer's line plays, at the
    cue's level when it set one. The chapter's own lines are never removed: every direction pass (audio, staging)
    numbers its cues against them, so taking one out would move every later cue by a line. Looping sounds and stops
    are never touched."""
    cues = [i for i, n in enumerate(nodes) if n.kind == "sfx" and n.why and not n.loop and not n.stop]
    written = [i for i, n in enumerate(nodes) if n.kind == "sfx" and not n.why and not n.staged and not n.loop and not n.stop]
    pairs = sorted((abs(c - w), c, w) for c in cues for w in written if abs(c - w) <= reach)
    drop: set[int] = set()
    used_w: set[int] = set()
    out = list(nodes)
    for _, c, w in pairs:
        if c not in drop and w not in used_w:
            drop.add(c)
            used_w.add(w)
            if nodes[c].level is not None and nodes[w].level is None:
                out[w] = nodes[w].model_copy(update={"level": nodes[c].level})
    return [n for i, n in enumerate(out) if i not in drop], len(drop)


def _node_for(config: StoryConfig, scene: Scene, c: Cue) -> Node | None:
    why = f"{c.kind}: {c.purpose}"
    common = {"when": c.when, "why": why, "fade": c.fade, "level": c.level}
    if c.kind == "accent" and c.what.startswith(MOTIF):
        who = c.what[len(MOTIF):]
        return Node(kind="sfx", cue=f"motif_{who}", text=f"musical motif of {who.replace('_', ' ')}", **common)
    if c.kind == "intensity":
        return Node(kind="music", intensity=c.intensity, when=c.when, why=why, fade=c.fade)
    if c.kind in ("sfx", "accent"):
        cue_id = c.id if c.text else c.what
        return Node(kind="sfx", cue=cue_id, text=c.text or c.what.replace("_", " "), loop=c.loop, **common)
    if c.kind == "stop":
        target = c.what
        return Node(kind="sfx", stop=target, **common)
    if c.kind == "ambience":
        return Node(kind="ambience", ambience=c.what, **common)
    if c.kind == "music":
        return Node(kind="music", music=c.what, intensity=c.intensity, **common)  # type: ignore[arg-type]
    if c.kind == "silence":
        return Node(kind="music", music="silence", **common)
    return None


def intensity(plan_: AudioPlan, scene: Scene) -> list[dict[str, Any]]:
    """An audio-intensity strip per line: music level, ambience level and events, so the operator sees where music
    starts and stops, where accents land and which stretches rely on silence. An artistic reading, not a formula."""
    music, amb = 0.0, 0.0
    strip = []
    by_at: dict[int, list[Cue]] = {}
    for c in plan_.cues:
        by_at.setdefault(c.at, []).append(c)
    for i, n in enumerate(scene.nodes):
        events = []
        for c in by_at.get(i, []):
            if c.kind == "music":
                music = {"tense": 0.7, "dark": 0.7, "heroic": 0.9, "triumphant": 1.0, "eerie": 0.6, "sad": 0.5}.get(c.what, 0.5)
            elif c.kind == "silence":
                music = 0.0
            elif c.kind == "ambience":
                amb = 0.0 if c.what == "none" else (c.level or 0.5)
            elif c.kind in ("sfx", "accent"):
                events.append({"id": c.id, "kind": c.kind, "what": c.what})
        if n.kind in ("say", "narrate", "choice", "place"):
            strip.append({"i": i, "music": round(music, 2), "ambience": round(amb, 2), "events": events, "silent": music == 0 and amb <= 0.3})
    return strip
