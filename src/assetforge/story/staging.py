"""Staging direction per chapter: what the reader SEES happen while they read (owner's brief of 2026-11-17: characters
act, and the objects the lines name appear on screen with their sound).

The sprites are still pictures. Acting is therefore direction, not animation: a short **move** a character makes with a
line (a hop, a recoil, a slow slump, an entrance from the side), a **prop** (the torch, the pen, the ringing phone)
shown at the moment the text names it, together with its sound, a one-shot **effect** on the whole stage (a shake, a
flash) and the **light** of the place (dark, then the torch comes on). The vocabulary is small on purpose and its
timings are fixed in the player and in docs/narrative/30-staging.md, so the web player and the mobile app perform a
beat the same way.

Workflow (the same shape as `audio_direction`): `plan` (a model call over the numbered lines of a written chapter,
with the cast's expressions, the story's prop registry and the sounds already cued) → `clean` (only moves a character
can make where they stand, known props, catalog sounds) → `review` (deterministic: the opening of chapter 1 must never
sit still, the body must never dance, effects are rare) → `apply` writes the beats into the chapter: `move` on the
line a character speaks, a silent `show` for a listener's reaction, `prop`/`fx` nodes, and plain `sfx` nodes for the
prop's sound (looping sounds are stopped when the prop leaves). Staging owns every `move` and every node marked
`staged`; the chapter's words are never touched, so a re-plan replaces the beats cleanly.

Plans live in `staging/<scene>.json`; the story's props (one picture per id, the same every time) in `props.json`.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from assetforge.core.util import utcnow
from assetforge.errors import NotFoundError
from assetforge.story.models import (ENTER_MOVES, EXIT_MOVES, Cast, Condition, Effect, Id, Light, Move, Node, Performance,
                                     Scene, Stature, Strict, StoryConfig, World, core, to_id, weave)  # fmt: skip
from assetforge.story.project import StoryProject, write_atomic

if TYPE_CHECKING:
    from assetforge.story.steps import Ctx

PROMPT_VERSION = 1
BeatKind = Literal["act", "perform", "illustration", "prop", "put_away", "effect", "light"]
MOVES: dict[str, str] = {
    "hop": "a quick small jump: surprise, delight, a point landing",
    "jolt": "a sharp start, as if struck by the words: shock",
    "shake": "a fast side-to-side shake: anger, refusal, denial",
    "tremble": "a small fast shiver that lasts a second: fear, cold, rage held in",
    "nod": "a small dip of the body: agreement, acknowledgement",
    "bow": "a slow deep dip and return: respect, submission, mock courtesy",
    "tilt": "the body tips a few degrees and stays: doubt, curiosity, softness",
    "lean_in": "comes closer to the viewer and stays: threat, a secret, intimacy",
    "recoil": "a quick step back and stays back: fear, disgust, being caught",
    "slump": "sinks slowly and darkens: defeat, grief, shame",
    "rise": "draws up taller: resolve, pride, power arriving",
    "sway": "a slow unsteady sway: dizzy, weak, drunk, exhausted",
    "turn_away": "turns their back on the viewer and stays: refusal, hiding a face, dismissal",
    "enter_left": "walks on from the left edge (only when the character comes on with this line)",
    "enter_right": "walks on from the right edge (only when the character comes on with this line)",
    "exit_left": "walks off to the left (only on the line where the character leaves)",
    "exit_right": "walks off to the right (only on the line where the character leaves)",
}
EFFECTS: dict[str, str] = {
    "shake": "the whole picture jolts once: a blow, a slammed door, an explosion, the ground moving",
    "flash": "one white flash: lightning, a camera, a blade catching light, a memory striking",
    "pulse": "the edges of the picture throb twice like a heartbeat: dread, pain, the moment before",
    "push_in": "the picture moves slowly closer and stays for the line: a realisation, a reveal",
}
LIGHTS: dict[str, str] = {
    "normal": "the place as painted",
    "dim": "the light drops: a lamp turned down, a cloud, dusk indoors",
    "dark": "almost no light: a cellar, a power cut, a blown-out candle",
    "torch": "dark, with one pool of light in the middle of the picture: a torch, a lantern, a match held up",
    "red": "red light over everything: an alarm, a fire outside, a forge",
}
# how still the picture may sit, in text boxes without anything changing on screen (research: docs/narrative/30)
OPENING_BOXES = 20  # the first boxes of chapter 1 decide whether a reader stays
OPENING_GAP = 2  # chapter 1 opening: something visible changes at least every 2 boxes…
OPENING_RUN = 3  # …and never more than 3 boxes in a row are still
LATER_OPENING_RUN = 5  # the opening of any later chapter
BODY_RUN = 9  # anywhere: a longer still stretch reads as talking heads
BODY_BUSY = 0.6  # body: more than this many moves per box reads as "interpretative dance"
MAX_EFFECTS = 4  # one-shot effects per chapter
MAX_SAME_MOVE = 4  # one character repeating one move becomes a tic
PROP_WORDS = 220  # about one prop per this many words, at most
MAX_HELD = 2  # props held on screen at once
MAX_NEW_PERFORMANCES = 3  # new full-body performance sprites a chapter may ask for (reusing one is free)
MAX_ILLUSTRATIONS = 2  # composed illustrations in a chapter, the writer's own included
ROOM = "made room on stage"  # the marker of a `hide` the blocking put in


class Beat(Strict):
    id: Id
    kind: BeatKind
    at: int = Field(description="The `i` of the line this beat plays with")
    purpose: str = Field(description="Why the reader should see this here, in a few words")
    character: Id | None = Field(None, description="act: who moves (must be on stage at that line)")
    move: Move | None = Field(None, description="act: the move")
    expression: Id | None = Field(None, description="act, only for a silent reaction on someone else's line or a "
                                                    "narration line: the face they show, from their own list")  # fmt: skip
    option: int | None = Field(None, description="act on a choice's reaction line: the option's `o`")
    reaction: int | None = Field(None, description="act on a choice's reaction line: the line's `r`")
    performance: Id | None = Field(None, description="perform: a snake_case name for the full-body performance "
                                                     "('kneels_at_the_table'); reuse a name from PERFORMANCES when it is the same action")  # fmt: skip
    body: str = Field("", description="perform: what the WHOLE body does, for the painter: posture, how the figure is "
                                      "turned to the viewer (front, three-quarter, profile, back), where the weight is, legs "
                                      "and feet, arms and hands, head and gaze, how clothes and hair hang. One person, alone")  # fmt: skip
    stature: Stature | None = Field(None, description="perform: how tall the figure is in it")
    hold: int = Field(1, ge=1, le=6, description="perform: how many text boxes the performance stays before the person stands as before")
    cg: Id | None = Field(None, description="illustration: a snake_case id for the picture")
    picture: str = Field("", description="illustration: the staged moment for the painter: who is where, who stands, sits "
                                         "or kneels, how each is turned, the distance between them, what they touch, the "
                                         "furniture and the camera")  # fmt: skip
    prop: Id | None = Field(None, description="prop / put_away: the object's id (reuse an id from PROPS when it is the same object)")
    name: str = Field("", description="prop: what a reader would call it ('the sealed order')")
    look: str = Field("", description="prop: what the object looks like, for the painter: material, colour, size, wear. One sentence, no hands, no people")
    stay: bool = Field(False, description="prop: true keeps it in a corner while it is in use (a lit torch, a ringing "
                                          "phone) until a put_away beat; false shows it large for one text box")  # fmt: skip
    cue: Id | None = Field(None, description="prop: a snake_case name for its sound ('torch_click'); the same name = the same sound")
    recipe: str = Field("", description="prop sound: the closest catalog recipe")
    sound: str = Field("", description="prop sound: what it sounds like, material and distance ('a brass lighter flicked open, close')")
    loop: bool = Field(False, description="prop sound: it continues while the prop is on screen (ringing, scratching, ticking)")
    effect: Effect | None = None
    light: Light | None = None
    when: list[Condition] = Field(default_factory=list, description="Only on paths where these hold")
    status: Literal["planned", "approved", "rejected"] = "planned"


class StagePlan(Strict):
    scene: Id
    summary: str = Field("", description="How the chapter is staged, in 2-3 sentences")
    beats: list[Beat] = Field(default_factory=list)
    reviewed: dict[str, Any] = Field(default_factory=dict)
    applied_at: str | None = None
    prompt_version: int = PROMPT_VERSION
    text_hash: str = Field("", description="The words the plan was made for (`text_hash`); other words = a stale plan")


class PlanAnswer(Strict):
    summary: str
    beats: list[Beat]


class PropEntry(Strict):
    id: Id
    name: str = ""
    look: str = ""
    first_scene: str = ""


# ---------------------------------------------------------------------- storage


def _path(project: StoryProject, scene_id: str):  # noqa: ANN202
    return project.root / "staging" / f"{scene_id}.json"


def load(project: StoryProject, scene_id: str) -> StagePlan | None:
    path = _path(project, scene_id)
    if not path.exists():
        return None
    return StagePlan(**json.loads(path.read_text()))


def save(project: StoryProject, plan_: StagePlan) -> None:
    write_atomic(_path(project, plan_.scene), json.dumps(plan_.model_dump(mode="json"), indent=2))


def load_props(project: StoryProject) -> dict[str, PropEntry]:
    path = project.root / "props.json"
    if not path.exists():
        return {}
    return {p["id"]: PropEntry(**p) for p in json.loads(path.read_text()).get("props", [])}


def save_props(project: StoryProject, props: dict[str, PropEntry]) -> None:
    write_atomic(project.root / "props.json", json.dumps({"props": [p.model_dump() for p in props.values()]}, indent=2))


# ---------------------------------------------------------------------- the lines a plan points at


def lines(scene: Scene) -> list[dict[str, Any]]:
    """The chapter's own nodes, numbered as the plan addresses them, with who is on stage for each. Sounds already
    cued by the audio direction are listed on the line they play with, so a shake can land on its thud."""
    out: list[dict[str, Any]] = []
    on: dict[str, str] = {}
    sounds: list[str] = []
    picture = False  # a full-screen illustration is up: nobody on stage can be seen
    i = 0
    for n in scene.nodes:
        if n.kind == "cg":
            picture = True
        elif n.kind in ("show", "hide", "place") and not n.staged:
            picture = False
        if n.why:  # an audio cue: belongs to the next line
            if n.kind == "sfx" and n.cue:
                sounds.append(n.text or n.cue)
            continue
        if n.staged:
            continue
        row: dict[str, Any] = {"i": i, "kind": n.kind}
        if n.kind == "say":
            on[n.speaker or ""] = n.expression or on.get(n.speaker or "", "neutral")
            row |= {"who": n.speaker, "face": on[n.speaker or ""], "text": n.text or ""}
        elif n.kind == "narrate":
            row["text"] = n.text or ""
        elif n.kind == "show":
            on[n.character or ""] = n.expression or on.get(n.character or "", "neutral")
            row |= {"who": n.character, "face": on[n.character or ""]}
        elif n.kind == "hide":
            on.pop(n.character or "", None)
            row["who"] = n.character
        elif n.kind == "place":
            on.clear()
            row["text"] = f"→ {n.location} {n.time or ''} {n.text or ''}".strip()
        elif n.kind == "cg":
            row["text"] = f"[full-screen illustration] {n.text or n.cg}"
        elif n.kind == "sfx":
            row["text"] = n.text or n.cue or ""
        elif n.kind == "choice":
            row["options"] = [{"o": o, "text": c.text, "reaction": [{"r": r, "who": ln.speaker, "text": ln.text}
                                                                     for r, ln in enumerate(c.reaction)]}
                              for o, c in enumerate(n.choices)]  # fmt: skip
        if n.kind in ("say", "narrate", "choice", "place", "cg"):
            row["on_stage"] = [] if picture else sorted(c for c in on if c)
            if picture:
                row["illustration"] = True
            if sounds:
                row["sounds"] = sounds
                sounds = []
        if n.kind in ("say", "narrate", "show", "hide", "place", "cg", "choice", "sfx"):
            out.append(row)
        i += 1
    return out


def sound_catalog() -> dict[str, str]:
    from assetforge.audio.recipes import RECIPES

    return {name: r.description for name, r in sorted(RECIPES.items())}


# ---------------------------------------------------------------------- prompt


def prompt(config: StoryConfig, world: World | None, cast: Cast | None, scene: Scene, *, number: int = 1,
           props: dict[str, PropEntry] | None = None, canon_props: list[Any] | None = None, note: str = "",
           identities: dict[str, dict[str, Any]] | None = None) -> str:  # fmt: skip
    from assetforge.story.prompts import bible

    numbered = lines(scene)
    people = sorted({ln["who"] for ln in numbered if ln.get("who")})
    chars = {c.id: c for c in (cast.characters if cast else [])}
    cast_block = [{"id": cid, "name": chars[cid].name, "personality": chars[cid].personality, "faces": chars[cid].expressions,
                   "look": chars[cid].look, **({"moves_like": identities[cid]} if identities and cid in identities else {}),
                   "performances": [{"performance": p.id, "body": p.brief, "stature": p.stature} for p in chars[cid].performances]}
                  for cid in people if cid in chars]  # fmt: skip
    cgs = sum(1 for n in scene.nodes if n.kind == "cg")
    boxes = sum(1 for ln in numbered if ln["kind"] in ("say", "narrate"))
    words = sum(len(str(ln.get("text", "")).split()) for ln in numbered if ln["kind"] in ("say", "narrate"))
    example = {"summary": "He arrives fast and stays too close; the order is the only object and it is shown once; the "
                          "cellar is dark until her lantern.",
               "beats": [
                   {"id": "dark", "kind": "light", "at": 0, "light": "dark", "purpose": "the cellar has no lamp"},
                   {"id": "varo_in", "kind": "act", "at": 2, "character": "varo", "move": "enter_right", "purpose": "he comes down the stairs behind you"},
                   {"id": "order", "kind": "prop", "at": 3, "prop": "sealed_order", "name": "the sealed order",
                    "look": "A folded sheet of cream paper closed with a cracked disc of dark red wax, a grey ribbon under the seal",
                    "cue": "paper_unfold", "recipe": "page_turn", "sound": "stiff paper unfolded once, close", "purpose": "the thing the scene turns on"},
                   {"id": "varo_close", "kind": "act", "at": 5, "character": "varo", "move": "lean_in", "purpose": "the threat is made quietly"},
                   {"id": "mira_down", "kind": "perform", "at": 6, "character": "mira", "performance": "backs_into_the_wall",
                    "body": "Three-quarter view turned away to her left, back and one shoulder pressed against a wall that is not in the picture, "
                            "knees slightly bent, weight on the back foot, both hands flat behind her, chin tucked, eyes on the floor",
                    "stature": "standing", "hold": 2, "purpose": "she makes herself small the way she always has"},
                   {"id": "handover", "kind": "illustration", "at": 11, "cg": "order_changes_hands",
                    "picture": "Low camera in the dark cellar: Varo stands over Mira, who has sunk to one knee on the flagstones and holds the "
                               "sealed order up to him in both hands; he looks past it at the stairs; her lantern on the floor lights them from below",
                    "purpose": "who holds power in this room"},
                   {"id": "mira_flinch", "kind": "act", "at": 5, "character": "mira", "move": "recoil", "expression": "afraid", "purpose": "she hears it too"},
                   {"id": "lantern", "kind": "prop", "at": 8, "prop": "lantern", "name": "Mira's lantern", "stay": True,
                    "look": "A small tin lantern with one cracked glass side and a wire handle, a stub of candle inside",
                    "cue": "lantern_strike", "recipe": "fire_ignite", "sound": "a match struck and a wick catching", "purpose": "light arrives"},
                   {"id": "lit", "kind": "light", "at": 8, "light": "torch", "purpose": "the lantern is the only light"},
                   {"id": "slam", "kind": "effect", "at": 14, "effect": "shake", "purpose": "the door above is kicked"},
                   {"id": "lantern_out", "kind": "put_away", "at": 16, "prop": "lantern", "purpose": "she hides it under her coat"},
                   {"id": "dark_again", "kind": "light", "at": 16, "light": "dark", "purpose": "and the cellar is black again"}]}  # fmt: skip
    opening = number == 1
    blocks = [
        bible(config, world),
        "PEOPLE IN THIS CHAPTER (a face is only ever one from that person's own list):\n" + json.dumps(cast_block, ensure_ascii=False, separators=(",", ":")),
        "MOVES (what a still sprite can do; `kind: act`):\n" + json.dumps(MOVES, ensure_ascii=False, separators=(",", ":")),
        "EFFECTS on the whole picture (`kind: effect`):\n" + json.dumps(EFFECTS, ensure_ascii=False, separators=(",", ":"))
        + "\nLIGHT of the place (`kind: light`; stays until changed; a `place` line resets it):\n" + json.dumps(LIGHTS, ensure_ascii=False, separators=(",", ":")),
        "PROPS already in this story (reuse the id when it is the same object; its picture is already fixed):\n"
        + json.dumps([{"id": p.id, "name": p.name, "look": p.look} for p in (props or {}).values()], ensure_ascii=False, separators=(",", ":"))
        + ("\nOBJECTS WITH A FIXED LOOK IN THIS WORLD (use that look when one of them is the prop):\n"
           + json.dumps([{"name": x.name, "look": x.look} for x in canon_props], ensure_ascii=False, separators=(",", ":")) if canon_props else ""),
        "SOUND RECIPES for a prop's sound (`recipe` is one of these names):\n" + json.dumps(sound_catalog(), ensure_ascii=False, separators=(",", ":")),
        f"CHAPTER {number} · {scene.title} · {boxes} text boxes, about {words} words.\n"
        "LINES (`at` is a line's `i`; `on_stage` is who the reader can see on that line (nobody while an "
        "`illustration` fills the screen); `sounds` are sound cues already placed on it):\n" + json.dumps(numbered, ensure_ascii=False, separators=(",", ":")),
        "You are the stage director of a visual novel read on a phone. The sprites are still pictures: a character "
        "acts through a MOVE made with a line, never through a new drawing. Read the chapter as a director reads a "
        "script and decide what the reader SEES happen.\n"
        "ACTING. (1) A move belongs to the person the line is about: the speaker on their own line, or a LISTENER "
        "reacting on someone else's line or on a narration line (then give `expression` too, a face from their list; "
        "never give `expression` on a line that person speaks, the line has its own). (2) Only people in `on_stage` "
        "for that line can move; `enter_*` only on the line where a person comes on, `exit_*` only on a `hide` line. "
        "(3) The move must be what THIS person would do: a proud man does not hop, a frightened clerk does not lean "
        "in. Read their personality. (4) Held moves (lean_in, recoil, slump, rise, tilt, turn_away) last for that one "
        "line and then the person stands normally again, so place them on the line where the pressure is. (5) Never "
        "decorate: a line that is plain talk gets nothing. (6) For a choice's reaction lines, set `at` to the choice's "
        "`i` plus `option` and `reaction`; the mover must be that line's speaker.\n"
        "FULL-BODY PERFORMANCES (`kind: perform`). The people on stage are actors, and an actor's body tells the story: "
        "posture, how they are turned, where their weight is, what their legs do. A move only shifts a standing "
        "picture. When the moment needs the body itself to do something a standing figure cannot (drop to the knees, "
        "stagger back with an arm thrown up, turn the back on someone, brace both hands on a table that is not in the "
        "picture, fold over, crouch, reach out, shield someone, sit down hard, bow from the waist), ask for a "
        "performance: a new full-body sprite of that one person, painted once and reused. Give it a `performance` "
        "name, `body` (the whole figure: posture, orientation, weight, legs and feet, arms and hands, head and gaze), "
        "`stature`, and `hold` (text boxes it stays; then they stand as before). RULES: (1) it is THIS person's way of "
        "doing it: read `moves_like` and their personality; a proud woman goes rigid before she breaks and when she "
        "breaks the contrast is total, a careful servant makes herself small, a forceful man closes distance, and no "
        "two people show fear, anger or grief with the same body. (2) Reuse a name from that person's `performances` "
        f"whenever the same action fits; ask for at most {MAX_NEW_PERFORMANCES} NEW performances in this chapter, on its "
        "strongest physical moments, never for a feeling a face from `faces` and a move already carry. (3) One person "
        "alone, no furniture, no other people, nothing held that is not part of their look: a figure cut out to stand "
        "on any background. (4) Not every figure faces the viewer: use three-quarter, profile and back views when the "
        "moment turns someone away.\n"
        "ILLUSTRATIONS (`kind: illustration`). When the moment IS the blocking (people touching, one kneeling before "
        "another, someone seated at a desk or a bedside, a crowd and one figure, a struggle, a fall among things), it "
        "cannot be made of separate cut-outs: ask for one composed picture with `cg` and `picture` (who is where, who "
        "stands, sits or kneels, how each is turned, eyelines, distance, what they touch, furniture, camera), on the "
        f"line it shows. A chapter has at most {MAX_ILLUSTRATIONS} illustrations and this one already has {cgs} (the "
        "lines marked `[full-screen illustration]`: never illustrate those moments again); choose another peak, where "
        "the picture alone would tell a reader what just happened.\n"
        "PROPS. When a line puts an object in someone's hand or under the reader's eyes and the moment turns on it (a "
        "letter opened, a torch switched on, a pen signing, a phone ringing, a blade drawn, a coin set down), show "
        "it: `kind: prop` on that exact line, with `look` written for a painter. `stay: false` shows it large for "
        "that one text box (a reveal); `stay: true` keeps it small in a corner while it is in use, until a "
        "`put_away` beat on the line where it is pocketed, answered, blown out or dropped. Give it its sound when it "
        "makes one at that moment (`cue`, `recipe`, `sound`; `loop: true` when the sound goes on while the prop is "
        "there: a phone ringing until answered, a pen scratching while it writes), unless `sounds` on that line "
        "already has it. An object merely mentioned is not a prop; an object the plot turns on is. About one prop per "
        f"{PROP_WORDS} words at most, never two new props on one line, and the same object keeps one id for the whole story.\n"
        "EFFECTS AND LIGHT. An effect needs a physical or inner cause on that exact line (a blow, a slam, lightning, "
        "a realisation); at most four in the chapter and never two flashes within three lines. Light changes when the "
        "story's light changes (a lamp goes out, a torch comes on, an alarm starts) and stays until the story changes it back.",
        (f"THIS IS THE OPENING OF THE STORY. A reader decides in the first minute whether to stay, so the first "
         f"{OPENING_BOXES} text boxes must never sit still: something visible changes at least every {OPENING_GAP} "
         f"boxes (an entrance, a move, a reaction, a prop, a light or an effect) and never {OPENING_RUN + 1} boxes in "
         "a row pass with a frozen picture. Whoever applies the pressure in the scene comes ON with an entrance, not "
         "a fade; the first object the scene turns on is shown; what the protagonist can do is shown by something on "
         "screen, not told. After that, ease off: " if opening else
         "The first dozen boxes of a chapter re-hook the reader: an entrance or a move in the first three boxes, no "
         f"more than {LATER_OPENING_RUN} still boxes in a row there. After that: ")
        + "in the body one beat every three to five boxes, spiking at each choice, reveal and reversal, and quiet "
        "through plain talk. A beat on every line is worse than none: the reader stops seeing them.",
        "BLOCK THE SCENE LIKE A DIRECTOR. Before placing beats, see the room: who holds the space and who is pressed, "
        "who is nearer the door, who turns toward whom. Then let entrances come from the side the person would come "
        "from, let the one with power stay still while the other moves, and let distance change when the relationship "
        "does. A reader with the text hidden should still read the scene from the bodies.",
        "Every beat has a `purpose`. Answer with a `summary` and the `beats` in reading order.",
        "EXAMPLE OF THE SHAPE (another story):\n" + json.dumps(example, ensure_ascii=False, separators=(",", ":")),
    ]  # fmt: skip
    if note:
        blocks.append(f"REVISION NOTE: {note}")
    return "\n\n".join(blocks)


PROP_HINTS = {"letter": ("page_turn", "paper unfolded"), "torch": ("switch", "a torch switched on"), "lantern": ("fire_ignite", "a wick catching"),
              "phone": ("phone_ring", "a phone ringing"), "pen": ("pen_scratch", "a pen scratching on paper"),
              "coin": ("coin", "a coin set down"), "key": ("lever", "a key turning"), "book": ("page_turn", "a page turned"),
              "knife": ("sword_swing", "a blade drawn"), "sword": ("sword_swing", "a blade drawn")}  # fmt: skip


def offline_builder(scene: Scene) -> Any:
    """A deterministic plan for tests and demos: an entrance for the first person to appear, a reaction move on the
    first exclaimed line, the first object a line names as a prop with its sound, a shake on the first loud word."""

    def build(_: Any) -> dict[str, Any]:
        ls = lines(scene)
        beats: list[dict[str, Any]] = []
        seen: set[str] = set()
        for ln in ls:
            who = ln.get("who")
            if ln["kind"] in ("say", "show") and who and who not in seen:
                seen.add(who)
                if len(seen) == 1:
                    beats.append({"id": f"{who}_in", "kind": "act", "at": ln["i"], "character": who, "move": "enter_left", "purpose": "they arrive"})
            elif ln["kind"] == "say" and "!" in ln.get("text", "") and not any(b["kind"] == "act" and b["move"] == "jolt" for b in beats):
                beats.append({"id": f"{who}_jolt", "kind": "act", "at": ln["i"], "character": who, "move": "jolt", "purpose": "the line bursts out"})
            text = str(ln.get("text", "")).lower()
            if ln["kind"] in ("say", "narrate") and not any(b["kind"] == "prop" for b in beats):
                hit = next((w for w in PROP_HINTS if re.search(rf"\b{w}\b", text)), None)
                if hit:
                    recipe, sound = PROP_HINTS[hit]
                    beats.append({"id": f"{hit}_shown", "kind": "prop", "at": ln["i"], "prop": hit, "name": f"the {hit}",
                                  "look": f"A {hit}, worn with use", "cue": f"{hit}_sound", "recipe": recipe, "sound": sound,
                                  "loop": hit in ("phone", "pen"), "stay": hit in ("torch", "lantern", "phone"), "purpose": "the line names it"})  # fmt: skip
            if ln["kind"] in ("say", "narrate") and re.search(r"\b(slam|crash|explod|thunder|strikes?)\w*", text) and not any(b["kind"] == "effect" for b in beats):
                beats.append({"id": "impact", "kind": "effect", "at": ln["i"], "effect": "shake", "purpose": "the blow lands"})
        return {"summary": "An entrance, one prop with its sound, a reaction and an impact.", "beats": beats}
    return build


# ---------------------------------------------------------------------- planning


def plan(ctx: Ctx, scene_id: str, *, note: str = "") -> StagePlan:
    from assetforge.story.steps import _ask

    project = ctx.project
    scene = project.load_scene(scene_id)
    if scene is None:
        raise NotFoundError(f"Chapter {scene_id!r} is not written yet")
    world = project.load("world") if project.has("world") else None
    cast = project.load("cast") if project.has("cast") else None
    number = 1
    if project.has("outline"):
        from assetforge.story.progress import chapter_numbers

        number = chapter_numbers(project.load("outline")).get(scene_id, 1)
    from assetforge.story import visual_canon

    canon = visual_canon.load(project)
    canon_props = list(canon.props) if canon is not None else None
    props = load_props(project)
    bare = _bare(scene)
    text = prompt(ctx.config, world, cast, bare, number=number, props=props, canon_props=canon_props, note=note,
                  identities=movement_identities(ctx, {n.speaker or n.character for n in bare.nodes if n.speaker or n.character}))
    answer: PlanAnswer = _ask(ctx, f"staging.{scene_id}", text, PlanAnswer, offline_builder(bare), fresh=bool(note))
    cleaned, notes = clean(answer, bare, cast, props)
    result = StagePlan(scene=scene_id, summary=cleaned.summary, beats=cleaned.beats, text_hash=text_hash(bare))
    result.reviewed = review(result, bare, number)
    result.reviewed["cleaned"] = notes
    save(project, result)
    return result


def movement_identities(ctx: Ctx, people: set[str | None]) -> dict[str, dict[str, Any]]:
    """How each person holds themself and moves (the acting profile of `story/acting.py`, drafted once per person the
    first time a chapter with them is staged): the director must give a proud woman, a careful servant and a forceful
    man three different bodies for the same feeling. A profile that cannot be drafted is simply absent."""
    from assetforge.errors import AssetForgeError
    from assetforge.story import acting

    project = ctx.project
    cast = project.load("cast") if project.has("cast") else None
    known = {c.id for c in cast.characters} if cast else set()
    data = acting.load(project)
    out: dict[str, dict[str, Any]] = {}
    for cid in sorted(c for c in people if c and c in known):
        if cid not in data.profiles:
            try:
                data = acting.profile(ctx, cid)
            except (AssetForgeError, ValueError, KeyError):
                continue
        prof = data.profiles.get(cid)
        if prof is not None:
            out[cid] = {k: v for k, v in {"resting": prof.resting_posture, "habits": prof.mannerisms, "shows_feeling": prof.expression_style,
                                          "presence": prof.presence, "under_stress": prof.under_stress,
                                          "never": prof.out_of_character}.items() if v}  # fmt: skip
    return out


def bare(scene: Scene) -> Scene:
    """The chapter without earlier staging (audio cues stay: the plan syncs to them)."""
    nodes = [_no_moves(n) for n in scene.nodes if not n.staged]
    return scene.model_copy(update={"nodes": nodes})


_bare = bare


def text_hash(scene: Scene) -> str:
    """A digest of the chapter's own lines (kinds, speakers, words, choices): a plan's `at` numbers only mean anything
    for the text they were counted on, so a rewritten chapter makes its plan stale."""
    import hashlib

    rows = [(n.kind, n.speaker or n.character, n.text, n.location, n.cg, [(c.text, [(ln.speaker, ln.text) for ln in c.reaction]) for c in n.choices])
            for n in core(scene.nodes)]  # fmt: skip
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def unstaged(project: StoryProject) -> list[str]:
    """Written chapters whose words have no applied staging plan (none yet, a stale one, or one never written in)."""
    out = []
    root = project.root / "scenes"
    for path in sorted(root.glob("*.json")) if root.is_dir() else []:
        scene = project.load_scene(path.stem)
        if scene is None:
            continue
        plan_ = load(project, scene.id)
        if plan_ is None or plan_.applied_at is None or plan_.text_hash != text_hash(scene):
            out.append(scene.id)
    return out


def _no_moves(n: Node) -> Node:
    if n.kind == "choice" and any(ln.move for c in n.choices for ln in c.reaction):
        return n.model_copy(update={"choices": [c.model_copy(update={"reaction": [ln.model_copy(update={"move": None}) for ln in c.reaction]})
                                                for c in n.choices]})  # fmt: skip
    return n.model_copy(update={"move": None, "pose": None}) if n.move or n.pose else n


def clean(answer: PlanAnswer, scene: Scene, cast: Cast | None, props: dict[str, PropEntry] | None = None) -> tuple[PlanAnswer, list[str]]:
    """Keep only beats the chapter can perform: a person who is on stage on that line, a face from their own list,
    entrances and exits where someone really comes or goes, known sound recipes, sane indices; de-duplicate ids."""
    body = core(scene.nodes)
    rows = {ln["i"]: ln for ln in lines(scene)}
    faces = {c.id: set(c.expressions) for c in (cast.characters if cast else [])}
    recipes = sound_catalog()
    known = dict(props or {})
    notes: list[str] = []
    seen: set[str] = set()
    out: list[Beat] = []
    held: list[str] = []  # props staying on screen, in order
    have = {c.id: {p.id for p in c.performances} for c in (cast.characters if cast else [])}
    new_perf: set[tuple[str, str]] = set()
    pictures = sum(1 for n in body if n.kind == "cg")
    arrivals = set(_arrivals(body))
    exit_at = next((i for i, n in enumerate(body) if n.kind in ("jump", "ending", "branch") or (n.kind == "choice" and any(c.goto for c in n.choices))), len(body))
    for b in sorted(answer.beats, key=lambda x: x.at):
        bid, k = b.id, 2
        while bid in seen:
            bid, k = f"{b.id}_{k}", k + 1
        seen.add(bid)
        b = b.model_copy(update={"id": bid, "at": max(0, min(exit_at, b.at))})

        def drop(why: str, b: Beat = b) -> None:
            notes.append(f"{b.id}: {why}; dropped")

        if b.kind == "act":
            node = body[b.at] if b.at < len(body) else None
            if not b.character or not b.move or node is None:
                drop("an act needs a character and a move")
                continue
            if b.option is not None or b.reaction is not None:
                try:
                    line = node.choices[b.option or 0].reaction[b.reaction or 0]
                except (IndexError, AttributeError):
                    drop("no such reaction line")
                    continue
                if node.kind != "choice" or line.speaker != b.character or b.move in ENTER_MOVES | EXIT_MOVES:
                    drop("a reaction-line move belongs to that line's speaker")
                    continue
                out.append(b.model_copy(update={"expression": None}))
                continue
            if b.move in ENTER_MOVES and (b.character, b.at) not in arrivals:
                # the writer often shows a person one node before their first line: the entrance belongs to that node
                back = next((j for j in range(b.at - 1, max(-1, b.at - 3), -1) if (b.character, j) in arrivals), None)
                if back is not None and all(body[j].kind in ("show", "sfx", "say") for j in range(back, b.at)):
                    b = b.model_copy(update={"at": back})
                    node = body[back]
            row = rows.get(b.at, {})
            if row.get("illustration"):
                drop("a full-screen illustration covers the stage on that line")
                continue
            arrives = (b.character, b.at) in arrivals
            leaves = node.kind == "hide" and node.character == b.character
            if b.move in ENTER_MOVES and not arrives:
                drop(f"{b.character} does not come on at line {b.at}")
                continue
            if b.move in EXIT_MOVES and not leaves:
                drop(f"{b.character} does not leave at line {b.at}")
                continue
            if not arrives and not leaves and b.character not in row.get("on_stage", _on_stage_before(body, b.at)):
                drop(f"{b.character} is not on stage at line {b.at}")
                continue
            own_line = (node.kind == "say" and node.speaker == b.character) or (node.kind in ("show", "hide") and node.character == b.character)
            expr = None if own_line else b.expression
            if expr and expr not in faces.get(b.character, set()):
                notes.append(f"{b.id}: {b.character} has no face {expr!r}; the move is kept without it")
                expr = None
            out.append(b.model_copy(update={"expression": expr}))
        elif b.kind == "perform":
            if not b.character or not b.performance or b.at >= len(body):
                drop("a performance needs a character and a name")
                continue
            if rows.get(b.at, {}).get("illustration"):
                drop("a full-screen illustration covers the stage on that line")
                continue
            if b.character not in rows.get(b.at, {}).get("on_stage", _on_stage_before(body, b.at)) and (b.character, b.at) not in arrivals:
                drop(f"{b.character} is not on stage at line {b.at}")
                continue
            pid = to_id(b.performance)
            key = (b.character, pid)
            if pid in faces.get(b.character, set()):
                drop(f"{pid!r} is already one of {b.character}'s faces")
                continue
            if pid not in have.get(b.character, set()) and key not in new_perf:
                if not b.body.strip():
                    drop("a new performance needs `body` for the painter")
                    continue
                if len(new_perf) >= MAX_NEW_PERFORMANCES:
                    drop(f"already {MAX_NEW_PERFORMANCES} new performances in this chapter")
                    continue
                new_perf.add(key)
            out.append(b.model_copy(update={"performance": pid, "stature": b.stature or "standing", "body": b.body.strip()}))
        elif b.kind == "illustration":
            if not b.cg or not b.picture.strip():
                drop("an illustration needs an id and the picture")
                continue
            if any(n.kind == "cg" for n in body[max(0, b.at - 3):b.at + 4]):
                drop("an illustration is already shown at this moment")
                continue
            if pictures >= MAX_ILLUSTRATIONS:
                drop(f"the chapter already has {MAX_ILLUSTRATIONS} illustrations")
                continue
            pictures += 1
            out.append(b.model_copy(update={"cg": to_id(b.cg), "picture": b.picture.strip()}))
        elif b.kind == "prop":
            if not b.prop:
                drop("a prop needs an id")
                continue
            entry = known.get(b.prop)
            look = (entry.look if entry and entry.look else b.look).strip()
            if not look:
                drop("a prop needs a look for the painter")
                continue
            if b.stay and b.prop not in held:
                if len(held) >= MAX_HELD:
                    notes.append(f"{b.id}: already {MAX_HELD} props held; shown for one box instead")
                    b = b.model_copy(update={"stay": False})
                else:
                    held.append(b.prop)
            recipe = re.sub(r"[^a-z0-9_]", "_", b.recipe.lower())
            if recipe and recipe not in recipes:
                recipe = next((r for r in recipes if r in recipe or recipe in r), "")
            has_sound = bool(b.sound.strip() or recipe)
            cue = (b.cue or to_id(f"{b.prop}_{recipe or 'sound'}")) if has_sound else None
            known.setdefault(b.prop, PropEntry(id=b.prop, name=b.name or b.prop.replace("_", " "), look=look, first_scene=scene.id))
            out.append(b.model_copy(update={"look": look, "name": b.name or known[b.prop].name, "recipe": recipe, "cue": cue,
                                            "loop": b.loop and has_sound, "sound": b.sound.strip()}))  # fmt: skip
        elif b.kind == "put_away":
            if b.prop not in held:
                drop("put_away names no prop that is being held")
                continue
            held.remove(b.prop)
            out.append(b)
        elif b.kind == "effect":
            if not b.effect:
                drop("an effect beat needs an effect")
                continue
            out.append(b)
        elif b.kind == "light":
            if not b.light:
                drop("a light beat needs a light")
                continue
            out.append(b)
    return answer.model_copy(update={"beats": out}), notes


def _arrivals(body: list[Node]) -> list[tuple[str, int]]:
    on: set[str] = set()
    out: list[tuple[str, int]] = []
    for i, n in enumerate(body):
        if n.kind == "place":
            on.clear()
        who = n.speaker if n.kind == "say" else n.character if n.kind == "show" else None
        if who and who not in on:
            on.add(who)
            out.append((who, i))
        if n.kind == "hide" and n.character:
            on.discard(n.character)
    return out


def _on_stage_before(body: list[Node], at: int) -> set[str]:
    on: set[str] = set()
    for n in body[:at + 1]:
        if n.kind == "place":
            on.clear()
        who = n.speaker if n.kind == "say" else n.character if n.kind == "show" else None
        if who:
            on.add(who)
        if n.kind == "hide" and n.character:
            on.discard(n.character)
    return on


# ---------------------------------------------------------------------- what the reader sees change, box by box


def strip(scene: Scene) -> list[dict[str, Any]]:
    """One entry per text box (say, narrate, a place with text, a choice): what visibly changed since the box before
    (an entrance, an exit, a new face, a move, a prop, a light, an effect, an illustration, a new place). The reading
    behind the opening rules, the review and the linter's `static_opening`."""
    out: list[dict[str, Any]] = []
    on: dict[str, str] = {}
    pending: list[str] = []
    for i, n in enumerate(scene.nodes):
        k = n.kind
        if k == "place":
            on.clear()
            pending.append("place")
        elif k == "cg":
            pending.append("cg")
        elif k == "prop":
            pending.append("put_away" if n.stop else "prop")
        elif k == "fx":
            pending += [x for x in (n.effect, n.light and "light") if x]
        elif k == "hide" and n.character in on:
            on.pop(n.character, None)
            pending.append("exit")
        elif k in ("show", "say"):
            who = n.character if k == "show" else n.speaker
            if who:
                face = n.pose or n.expression or on.get(who, "neutral")
                if who not in on:
                    pending.append("entrance")
                elif on[who] != face:
                    pending.append("face")
                on[who] = face
            if n.move:
                pending.append("move")
        if k in ("say", "narrate", "choice") or (k == "place" and n.text):
            out.append({"i": i, "kind": k, "changes": pending, "words": len((n.text or "").split())})
            pending = []
            if k == "choice":  # the reaction lines are boxes too (one path's worth: the longest option)
                longest = max((c.reaction for c in n.choices), key=len, default=[])
                for ln in longest:
                    out.append({"i": i, "kind": "reaction", "changes": ["move"] if ln.move else (["face"] if ln.expression else []),
                                "words": len(ln.text.split())})  # fmt: skip
    return out


def longest_still(boxes: list[dict[str, Any]]) -> int:
    run = best = 0
    for b in boxes:
        run = 0 if b["changes"] else run + 1
        best = max(best, run)
    return best


def opening_report(scene: Scene, number: int = 1) -> dict[str, Any]:
    """How alive the chapter's first boxes are. Chapter 1 is held to the hook rules; later chapters to a looser one."""
    boxes = strip(scene)
    head = boxes[:OPENING_BOXES]
    first12 = head[:12]
    changed = sum(1 for b in head if b["changes"])
    limit = OPENING_RUN if number == 1 else LATER_OPENING_RUN
    still = longest_still(head if number == 1 else first12)
    issues = []
    if head and still > limit:
        issues.append({"level": "warning", "code": "static_opening",
                       "message": f"{still} text boxes in a row with nothing changing on screen in the opening (at most {limit})"})  # fmt: skip
    if number == 1 and first12 and sum(1 for b in first12 if b["changes"]) * OPENING_GAP < len(first12):
        issues.append({"level": "warning", "code": "thin_opening",
                       "message": f"only {sum(1 for b in first12 if b['changes'])} of the first {len(first12)} boxes change the picture; "
                                  f"the opening wants one at least every {OPENING_GAP}"})  # fmt: skip
    return {"boxes": len(head), "changed": changed, "longest_still": still, "issues": issues}


def review(plan_: StagePlan, scene: Scene, number: int = 1) -> dict[str, Any]:
    """Rules a director would check, on the chapter as it would play with this plan applied."""
    staged = _weave(scene, plan_)
    boxes = strip(staged)
    issues: list[dict[str, str]] = list(opening_report(staged, number)["issues"])

    def warn(code: str, message: str) -> None:
        issues.append({"level": "warning", "code": code, "message": message})

    body = boxes[OPENING_BOXES:]
    if longest_still(boxes) > BODY_RUN:
        warn("static_stretch", f"{longest_still(boxes)} text boxes in a row with a frozen picture; talking heads")
    moves = sum(b["changes"].count("move") for b in body)
    if body and moves / len(body) > BODY_BUSY:
        warn("over_staged", f"{moves} moves in {len(body)} boxes after the opening; when everything moves, nothing reads")
    effects = [b for b in plan_.beats if b.kind == "effect" and b.status != "rejected"]
    if len(effects) > MAX_EFFECTS:
        warn("effect_spam", f"{len(effects)} stage effects; keep them for the {MAX_EFFECTS} hardest moments")
    flashes = sorted(b.at for b in effects if b.effect == "flash")
    if any(b - a < 3 for a, b in zip(flashes, flashes[1:])):
        warn("flashes_close", "Two flashes within three lines; flashing is uncomfortable and can be unsafe")
    words = sum(b["words"] for b in boxes) or 1
    shown = [b for b in plan_.beats if b.kind == "prop" and b.status != "rejected"]
    if len(shown) > max(2, round(words / PROP_WORDS)):
        warn("prop_spam", f"{len(shown)} props for ~{words} words; an object on every line stops meaning anything")
    by_line: dict[int, int] = {}
    for b in shown:
        by_line[b.at] = by_line.get(b.at, 0) + 1
    if any(n > 1 for n in by_line.values()):
        warn("props_collide", "Two props appear on one line; the reader can look at one thing")
    tics: dict[tuple[str, str], int] = {}
    for b in plan_.beats:
        if b.kind == "act" and b.character and b.move and b.status != "rejected":
            tics[(b.character, b.move)] = tics.get((b.character, b.move), 0) + 1
    for (who, move), n in tics.items():
        if n > MAX_SAME_MOVE:
            warn("move_tic", f"{who} does {move!r} {n} times; a repeated move becomes a tic")
    for b in plan_.beats:
        if not b.purpose.strip():
            issues.append({"level": "error", "code": "no_purpose", "message": f"{b.id} has no purpose"})
    counts = {k: sum(1 for b in plan_.beats if b.kind == k and b.status != "rejected") for k in ("act", "perform", "illustration", "prop", "put_away", "effect", "light")}
    return {"ok": not any(i["level"] == "error" for i in issues), "issues": issues, "boxes": len(boxes), "words": words,
            "counts": counts, "opening": opening_report(staged, number), "longest_still": longest_still(boxes)}  # fmt: skip


# ---------------------------------------------------------------------- apply


def _weave(scene: Scene, plan_: StagePlan) -> Scene:
    """The chapter with the plan's beats written in (earlier staging replaced; audio cues untouched)."""
    nodes = [_no_moves(n) for n in scene.nodes]
    body_at = [i for i, n in enumerate(nodes) if not n.why and not n.staged]  # index in `nodes` of each own node
    body = [nodes[i] for i in body_at]
    inserts: dict[int, list[Node]] = {}
    pictures: dict[int, list[Node]] = {}  # illustrations go in last on their line: a `show` after one would clear it unseen
    loops: dict[str, str] = {}  # held prop → its looping cue

    def put(at: int, node: Node) -> None:
        inserts.setdefault(max(0, min(at, len(body))), []).append(node)

    def next_box(at: int) -> int:
        """The own-node index of the first text box at or after `at`."""
        return next((j for j in range(at, len(body)) if body[j].kind in ("say", "narrate", "choice") or (body[j].kind == "place" and body[j].text)), len(body) - 1)

    for b in plan_.beats:
        if b.status == "rejected" or b.at >= len(body) + 1:
            continue
        mark = {"staged": b.purpose or b.kind, "when": b.when}
        target = body[b.at] if b.at < len(body) else None
        if b.kind == "act" and target is not None:
            if b.option is not None or b.reaction is not None:
                choices = list(target.choices)
                o, r = b.option or 0, b.reaction or 0
                reaction = list(choices[o].reaction)
                reaction[r] = reaction[r].model_copy(update={"move": b.move})
                choices[o] = choices[o].model_copy(update={"reaction": reaction})
                body[b.at] = nodes[body_at[b.at]] = target.model_copy(update={"choices": choices})
            elif not b.expression and not b.when and ((target.kind == "say" and target.speaker == b.character)
                                                    or (target.kind in ("show", "hide") and target.character == b.character)):  # fmt: skip
                body[b.at] = nodes[body_at[b.at]] = target.model_copy(update={"move": b.move})
            else:  # a listener's reaction (or a gated one): a silent beat in front of the line
                put(b.at, Node(kind="show", character=b.character, expression=b.expression, move=b.move, **mark))
        elif b.kind == "perform" and target is not None:
            put(b.at, Node(kind="show", character=b.character, expression=b.performance, **mark))
            back = _face_before(body, b.at, b.character or "")
            end = b.at
            for _ in range(b.hold):  # the own-node index after the last text box the performance is held for
                end = next_box(end) + 1
            for j in range(b.at, min(end, len(body))):  # their own lines inside the hold keep the performance
                if body[j].kind == "say" and body[j].speaker == b.character:
                    body[j] = nodes[body_at[j]] = body[j].model_copy(update={"pose": b.performance})
            if end < len(body) and not (body[end - 1].kind == "hide" and body[end - 1].character == b.character):
                put(end, Node(kind="show", character=b.character, expression=back, staged=f"{b.character} stands as before", when=b.when))
        elif b.kind == "illustration":
            pictures.setdefault(max(0, min(b.at, len(body))), []).append(Node(kind="cg", cg=b.cg, text=b.picture, **mark))
        elif b.kind == "prop":
            put(b.at, Node(kind="prop", prop=b.prop, text=b.look, stay=b.stay, **mark))
            if b.cue:
                text = f"{b.recipe.replace('_', ' ')}: {b.sound}".strip(": ") if b.recipe else b.sound
                put(b.at, Node(kind="sfx", cue=b.cue, text=text or b.cue.replace("_", " "), loop=b.loop, **mark))
                if b.loop and b.stay:
                    loops[b.prop or ""] = b.cue
                elif b.loop:  # a prop shown for one box: its sound stops when that box is left
                    put(next_box(b.at) + 1, Node(kind="sfx", stop=b.cue, fade=0.3, **mark))
        elif b.kind == "put_away":
            put(b.at, Node(kind="prop", stop=b.prop, **mark))
            if b.prop in loops:
                put(b.at, Node(kind="sfx", stop=loops.pop(b.prop), fade=0.3, **mark))
        elif b.kind == "effect":
            put(b.at, Node(kind="fx", effect=b.effect, **mark))
        elif b.kind == "light":
            put(b.at, Node(kind="fx", light=b.light, **mark))
    for at, nodes_ in pictures.items():
        inserts.setdefault(at, []).extend(nodes_)
    out = weave(nodes, inserts, own="staged")
    from assetforge.story.validate import tidy_stage

    out, _ = tidy_stage(out, mark=ROOM)  # one person per position, three on stage; its own `hide`s are staged too
    exit_i = next((i for i, n in enumerate(out) if n.kind in ("jump", "ending", "branch") or (n.kind == "choice" and any(c.goto for c in n.choices))), None)
    if exit_i is not None and exit_i != len(out) - 1:  # an exit stays last
        out.append(out.pop(exit_i))
    return scene.model_copy(update={"nodes": out})


def _face_before(body: list[Node], at: int, who: str) -> str:
    """The face `who` wore before line `at` (what they go back to when a performance ends)."""
    face = "neutral"
    for n in body[:at]:
        if n.kind == "place":
            face = "neutral"
        if n.expression and (n.speaker if n.kind == "say" else n.character if n.kind == "show" else None) == who:
            face = n.expression
    return face


def apply(project: StoryProject, scene_id: str) -> dict[str, Any]:
    """Write the plan's beats into the chapter (replacing earlier staging), record the story's props, re-assemble."""
    from assetforge.story.steps import assemble

    plan_ = load(project, scene_id)
    scene = project.load_scene(scene_id)
    if plan_ is None or scene is None:
        raise NotFoundError(f"No staging plan or chapter for {scene_id}")
    if project.has("cast"):  # a performance is a sprite of that person from now on (painted once, reused by name)
        cast = project.load("cast")
        added = False
        people = []
        for c in cast.characters:
            known = {p.id for p in c.performances}
            new = {b.performance: Performance(id=b.performance, brief=b.body, stature=b.stature or "standing") for b in plan_.beats
                   if b.kind == "perform" and b.character == c.id and b.status != "rejected" and b.performance
                   and b.performance not in known and b.body}  # fmt: skip
            added = added or bool(new)
            people.append(c.model_copy(update={"performances": [*c.performances, *new.values()]}) if new else c)
        if added:
            project.save("cast", cast.model_copy(update={"characters": people}))
    staged = _weave(scene, plan_)
    project.save_scene(staged, backup=False)
    props = load_props(project)
    for b in plan_.beats:
        if b.kind == "prop" and b.prop and b.status != "rejected" and b.prop not in props:
            props[b.prop] = PropEntry(id=b.prop, name=b.name or b.prop.replace("_", " "), look=b.look, first_scene=scene_id)
    save_props(project, props)
    plan_.applied_at = utcnow()
    save(project, plan_)
    result: dict[str, Any] = {"scene": scene_id, "applied": sum(1 for b in plan_.beats if b.status != "rejected"),
                              "props": sorted({b.prop for b in plan_.beats if b.kind == "prop" and b.prop})}  # fmt: skip
    if project.has("outline"):
        try:
            result.update(assemble(project))
        except Exception as exc:  # noqa: BLE001 - a half-written story may not assemble; the chapter is still saved
            result["assemble_error"] = str(exc)
    return result


def remove(project: StoryProject, scene_id: str) -> dict[str, Any]:
    """Take the staging out of a chapter again (the plan file stays)."""
    scene = project.load_scene(scene_id)
    if scene is None:
        raise NotFoundError(f"No chapter {scene_id}")
    project.save_scene(_weave(scene, StagePlan(scene=scene_id)))
    return {"scene": scene_id, "removed": True}


def view(project: StoryProject, scene_id: str) -> dict[str, Any] | None:
    plan_ = load(project, scene_id)
    scene = project.load_scene(scene_id)
    if plan_ is None or scene is None:
        return None
    return {**plan_.model_dump(mode="json"), "lines": lines(_bare(scene)), "strip": strip(scene)}


def direct(ctx: Ctx, scenes: list[str] | None = None, *, write: bool = True, replan: bool = False, note: str = "") -> dict[str, Any]:
    """Stage the written chapters in reading order (so a prop first shown in chapter 2 keeps its id and picture in
    chapter 9): plan each chapter that has no plan for its current words (or every one named, or all with `replan`),
    and write the beats into it unless `write` is off."""
    project = ctx.project
    order: dict[str, int] = {}
    if project.has("outline"):
        from assetforge.story.progress import chapter_numbers

        order = chapter_numbers(project.load("outline"))
    written = [sid for sid in sorted(order, key=lambda s: order[s]) if project.load_scene(sid) is not None] if order else []
    unknown = [s for s in scenes or [] if s not in written]
    if unknown:
        raise NotFoundError(f"Not a written chapter: {', '.join(unknown)}", known=written)
    rows = []
    for sid in scenes or written:
        had = load(project, sid)
        fresh = had is not None and had.text_hash == text_hash(project.load_scene(sid))  # type: ignore[arg-type]
        plan_ = had if had is not None and fresh and not replan and not note and not scenes else plan(ctx, sid, note=note)
        row: dict[str, Any] = {"scene": sid, "chapter": order.get(sid), "planned": plan_ is not had, "beats": len(plan_.beats),
                               "counts": plan_.reviewed.get("counts", {}), "issues": plan_.reviewed.get("issues", []),
                               "cleaned": plan_.reviewed.get("cleaned", [])}  # fmt: skip
        if write:
            applied = apply(project, sid)
            row["applied"] = applied["applied"]
            row["props"] = applied["props"]
        rows.append(row)
    return {"chapters": rows, "props": [p.model_dump() for p in load_props(project).values()],
            "warnings": sum(len(r["issues"]) for r in rows)}  # fmt: skip
