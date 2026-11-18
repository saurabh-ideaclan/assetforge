# 30 · Staging: characters that act, objects on screen, contract 2.1

Owner's brief (2026-11-17): characters should be expressive through their acting; the things a line names (a torch, a
pen, a ringing phone) should appear on screen with their sound; the opening must hook the reader with more acting; and
the content JSON needs its next version for all of it. Research first (three Sonnet agents, web research), then the
build. Older stories are not changed: this is for stories made from here on.

## 1. What the research said

Sources and their limits are in §8. The parts the design rests on:

- **Still sprites act through small transforms, not new drawings.** Ren'Py's own built-ins are the reference numbers: a
  hop is two 150 ms legs of about 15 px (`chop`), a shake is 125 ms legs (`ruffled`), the screen punches (`vpunch`,
  `hpunch`) are ±10–15 px for 275 ms, entrances and dissolves are 0.5 s. Practitioners warn that `linear` motion reads
  as mechanical: ease everything.
- **What reads as emotion** (Of Sense and Soul, Mask of the Rose, Complex Relations devlogs): dimming whoever is not
  speaking; entrances from the side instead of pop-ins; a scale-up for threat or intimacy; a slow sink for defeat; and
  a slow breathing idle so a held line does not look frozen.
- **Restraint.** Big pose changes in quick succession read as "interpretative dance"; matching a face to every line is
  "paint-by-numbers"; constant camera movement tires the reader. Motion triggered by interaction must be switchable
  (WCAG 2.3.3), and flashes stay under three a second (WCAG 2.3.1).
- **Objects.** Two patterns cover almost every case: a large **card** in the middle for a reveal (the letter, the
  key), and a small **inset** in a corner while a thing is in use (the lit torch, the ringing phone), plus **light**
  (a dark place, then one pool of light). One-shot sounds land with the appearance; a sound that goes on (ringing,
  scratching) loops while the object is there and stops when it leaves. Each object is painted once and reused.
- **The first minute.** Episode's writer guidance: premise, main people and conflict inside the first minute; drop into
  the middle of the action; introduce only who is needed; show, do not explain. No source publishes a count of staging
  events per line, so the density numbers below are our own rule, chosen from that guidance and checkable.

## 2. The vocabulary

Small on purpose. The numbers are the specification: the web player (`exporters/vn_player/index.html`, table `MOVES`)
and the mobile app perform a beat the same way. Percentages are of the sprite's own box (Y of its height, X of its
width); every move turns about the feet. A test keeps the script model, the contract and the player's table identical.

| Move | What the sprite does | Time | Held | Reads as |
|---|---|---|---|---|
| `hop` | up 3.5 %, down | 300 ms | | surprise, delight, a point landing |
| `jolt` | up 2.2 % and 3 % larger, settles | 260 ms | | shock |
| `shake` | side to side ±2.4 %, decaying, 3 swings | 480 ms | | anger, refusal |
| `tremble` | ±0.7 % jitter | 900 ms | | fear, cold, rage held in |
| `nod` | down 1.6 %, up | 260 ms | | agreement |
| `bow` | down 4.5 %, pause, up | 1,100 ms | | respect, submission, mock courtesy |
| `sway` | ±2 % with ±1° | 1,800 ms | | dizzy, weak, exhausted |
| `tilt` | tips 3.5° | 260 ms | yes | doubt, curiosity |
| `lean_in` | 7 % larger | 500 ms | yes | threat, a secret, intimacy |
| `recoil` | 5 % away from the middle, 4 % smaller | 200 ms | yes | fear, disgust, being caught |
| `slump` | sinks 4 %, 18 % darker | 1,000 ms | yes | defeat, grief, shame |
| `rise` | up 2 %, 4 % larger | 700 ms | yes | resolve, pride, power arriving |
| `turn_away` | flips to face away, 20 % darker | 300 ms | yes | refusal, dismissal |
| `enter_left` / `enter_right` | slides in from that side, fading in | 420 ms | | an arrival with intent |
| `exit_left` / `exit_right` | slides out to that side, fading out | 380 ms | | leaving |

A **held** move keeps its end pose for the one text box it was made for and settles back (260 ms) when the next box
appears. Without an entrance move a character arrives with a 300 ms fade and a 2 % rise; without an exit move they
fade out in 300 ms. While someone speaks, everyone else on stage is dimmed (brightness 0.72, saturation 0.85,
200 ms transition); during narration nobody is dimmed. Every sprite breathes (1.2 % taller and back, 3.8 s,
ease-in-out, scaled from the feet), each starting at a random point of its cycle so nobody breathes in step.

| Effect (one shot, on the stage, never on the text) | What happens | Time |
|---|---|---|
| `shake` | the picture jolts ±1.4 % and settles | 300 ms |
| `flash` | white to 85 % and out | 380 ms |
| `pulse` | the edges throb dark red twice | 1,100 ms |
| `push_in` | the picture moves 6 % closer and stays for the box | 700 ms |

| Light (stays until changed; a new place resets it) | |
|---|---|
| `dim` | a 42 % dark wash |
| `dark` | an 80 % dark wash |
| `torch` | dark, with one soft pool of light in the middle of the picture |
| `red` | red light over everything |

**Props.** A `card` is centred above the characters (46 % of a portrait screen's width, 20 % of a landscape one), pops
in over 220 ms, and leaves when its text box is left. A `held` prop sits in the top right corner (22 % / 10 %), slides
in over 200 ms, and stays until it is put away; at most two at once. Both have a soft dark glow behind them so they
read on any background.

**Motion off.** The reader's "Motion" switch, or the system's reduce-motion setting, removes every move and effect;
faces, props and light still change, with fades only. Nothing in a story may depend on a move being seen.

## 3. Script format (`story/models.py`)

All optional; a script from before has none of it.

- `move` on `say`, `show`, `hide` (and on a choice's reaction line): what that character does with the line.
- kind `prop`: `prop` (id), `text` (what the object looks like, for the painter), `stay`; or `stop` naming a prop to put
  away. One picture per id for the whole story.
- kind `fx`: `effect` (one shot) and/or `light`.
- `staged`: why the beat is there. It marks the nodes the staging direction owns, as `why` marks audio cues.

A prop's sound is an ordinary `sfx` node beside it (looping sounds get a `stop` when the prop leaves), so sounds keep
one pipeline. `models.core(nodes)` is the chapter's own nodes, the numbering both direction passes plan against, and
`models.weave` replaces one pass's cues without disturbing the other's.

## 4. The staging direction (`story/staging.py`, CLI `story stage`)

A director call per written chapter (task `staging.<scene>`, a heavy kind: Opus on Claude), given the numbered lines,
who is on stage on each, each person's faces and personality, the story's props, the sounds already cued, and the
vocabulary above. It returns beats: `act` (a move, with a face when a listener reacts on someone else's line), `prop`
(with look and sound), `put_away`, `effect`, `light`. Then:

- `clean` keeps only what the chapter can perform: a mover who is on stage on that line; entrances only where someone
  comes on; exits only on a `hide`; a face from that person's own list; nobody moves while an illustration covers the
  stage; at most two held props.
- `review` reads the chapter as it would play (`strip`: what visibly changes per text box) and warns:
  `static_opening` (chapter 1: more than 3 still boxes in a row in the first 20; later chapters: more than 5 in the
  first 12), `thin_opening` (chapter 1: fewer than one change every 2 boxes in the first 12), `static_stretch` (more
  than 9 still boxes anywhere), `over_staged`, `effect_spam` (more than 4), `flashes_close`, `prop_spam` (more than
  about one per 220 words), `props_collide`, `move_tic` (one person, one move, more than 4 times).
- `apply` writes the beats into the chapter and never changes a word. A move rides on the mover's own line; a
  listener's reaction is a silent `show` in front of the line it answers.

The linter raises `static_opening` / `thin_opening` on chapter 1 as warnings. Props are painted by
`story assets --only props` (group `prop`, key `vn/<slug>/prop/<id>`, a transparent square cut-out) and their sounds by
the usual sound step. New recipe `pen_scratch` (pen, quill, pencil, chalk) for writing; `switch` covers a torch,
`phone_ring` a phone, `page_turn` paper, `fire_ignite` a match.

**The writer** (prompt version 6) is told to write for the stage and not to stage: people do things while they talk,
an object is named concretely on the line where it is handled, whoever applies pressure is a cast member who is on
stage, a listener reacts. Chapter 1's first part gets the first-minute rules: box 1 is an event, a person on screen by
box 2, the one applying pressure by box 4, a concrete object by box 6, at most two names in ten boxes, no backstory
before the first choice, never three still boxes. The outline is asked to put that person in the first scene's cast.

## 5. Content contract 2.1

Only one document changes: the chapter's `vn.presentation`. It is written with `"schemaVersion": "2.1"` when it uses
any of the following, and stays `"2.0"`, byte for byte, when it does not. Every other document stays 2.0, the catalog
included.

```jsonc
// a cue: what plays as a node is entered
"s_gate.n14": { "scene": "s7", "events": [
  { "id": "s_gate.n12",    "trigger": "onNodeEnter", "type": "sound",  "asset": "sfx.order_unfold", "gain": 1.0, "resumePolicy": "suppress" },
  { "id": "s_gate.n14.m",  "trigger": "onNodeEnter", "type": "move",   "characterId": "varo", "move": "lean_in", "resumePolicy": "suppress" },
  { "id": "s_gate.n13.fx", "trigger": "onNodeEnter", "type": "effect", "effect": "shake", "resumePolicy": "suppress" } ] }

// a scene state: what is on stage for that node
"s7": { "background": "bg.gate.night", "characters": [...], "overlays": [], "layoutProfile": "vn.stage", "audio": {...},
        "props": [ { "propId": "sealed_order", "asset": "prop.sealed_order", "mode": "card" },
                   { "propId": "lantern",      "asset": "prop.lantern",      "mode": "held" } ],
        "lighting": "torch" }
```

Rules for a client:

- `move` on a character who is in the node's scene state: perform it where they stand. `enter_*` names someone the
  previous state did not have and replaces the default arrival. `exit_*` names someone the previous state had and this
  one has not, and replaces the default leaving.
- A held move lasts until the node is left.
- `props` are complete per state, like `characters`: a prop that is no longer listed has left; one that is new arrives.
  `card` props are in the state of exactly the node they are shown with. `props` and `lighting` are absent, not empty,
  when there is nothing to show.
- `resumePolicy: "suppress"`: on resuming a save at a node, show the state (props, lighting) and replay no event.
- Prop pictures are ordinary image assets (`prop.<id>`) in the chapter's asset registry and download plan.

A release whose chapters use any of it requires `"minEngineVersion": "2.1.0"` and adds the capabilities it uses:
`stage.acting@1`, `stage.props@1`, `stage.effects@1`, `stage.lighting@1`. The catalog entry carries that engine
version, so an app that is too old keeps the release it has. `validate_release` refuses a presentation that uses
staging under 2.0, a release that does not ask for what a chapter uses, a move without its mover, and a prop without
its picture. The graph is untouched by staging, so adding it to a published story would keep its `graphId` and saves.

## 6. What the app has to build

Until the mobile app implements this, a 2.1 story must not be promoted to production: the app would refuse the release
(by `minEngineVersion`) and keep showing the older one, or nothing for a new story.

1. Keep one widget per character on stage between nodes (so it can move, enter and leave) instead of rebuilding the
   stage each node.
2. The move table of §2 as transforms about the sprite's bottom centre; held poses released on the next node.
3. A prop layer above the characters (card and held), a light layer between characters and props, and the four stage
   effects on the layer that holds background, characters and props, never on the dialogue box.
4. The reader's motion setting and the system's reduce-motion setting.
5. Declare engine 2.1.0 and the four capabilities.

## 7. Limits

- The off-cast cannot act: a threat from "the clerk" with no sprite leaves the stage empty. The writer rules now ask
  for the pressure to come from the cast, but a story may still need a sprite for a recurring minor figure.
- A move cannot land on a word inside a line; it plays as the line starts. Word-level timing would need the text
  reveal to carry markers.
- No emote symbols (sweat drop, anger vein): they suit comedy more than the stories made so far. Easy to add.
- The staging plan has no panel in the app yet (CLI and a run action only). The chapter reader shows the beats.
- Nothing here has been seen on a real phone in the mobile app; the web player is the reference.

## 8. Sources

Verified by the research agents: Ren'Py `00definitions.rpy` and its transitions/transforms docs; Naninovel guides
(special effects, characters, API); TyranoScript tag reference; Episode Writer's Portal ("Hooking your readers with a
great Episode 1", "Tips for strengthening your Episode 1", basic directing); devlogs for Of Sense and Soul (VN
cinematography), Mask of the Rose (Failbetter), Complex Relations (sprite dynamics, CGs and visual beats), Argent Games
(animation while talking); WCAG 2.3.1 and 2.3.3; Ren'Py `notify` timings; ITU-R BT.1359 sync figures (secondary).
Not verifiable and treated as such: staging in Ace Attorney, Danganronpa, Persona, Choices and Chapters; any retention
number for interactive-story apps; any published count of staging events per line; sound-leads-picture timings.

## 9. Full-body performances and composed illustrations (same day, owner's second brief)

The owner's instruction: stop treating characters as portrait sprites with interchangeable hand gestures; treat them as
actors in a staged production. The story decides the acting, the acting decides the poses, and only what the scenes
need is painted. Built into the staging direction, not as a separate pose system:

- **Performance** (`kind: perform`): a full-body sprite of one person doing one thing a standing figure cannot (on the
  knees, staggered back with an arm up, turned away, folded over, bowing from the waist), in any orientation
  (three-quarter, profile, back). The director names it, writes `body` (posture, orientation, weight, legs and feet,
  arms and hands, head and gaze), gives its `stature` (standing 1.0, bowed 0.86, seated 0.74, kneeling 0.64, fallen
  0.42 of a standing figure's height) and how many text boxes it is held. It becomes a sprite of that person
  (`Character.performances`, key `vn/<slug>/char/<id>/<performance>`), painted once from the neutral master and reused
  by name in later chapters. At most three NEW performances per chapter; reuse is free.
- On the page: a staged `show` with the performance as the sprite; the performer's own lines inside the hold carry
  `pose` (shown instead of the line's face); a staged `show` returns them to the face they wore before.
- **Movement identity**: the first time someone is staged, their acting profile is drafted (`story/acting.py`: resting
  posture, habits, how they show or hide feeling, under stress, what they would never do) and handed to the director
  as `moves_like`, with the instruction that no two people show fear, anger or grief with the same body.
- **Illustration** (`kind: illustration`): when the moment IS the blocking (people touching, one kneeling before
  another, someone seated at a desk, a fall among furniture) separate cut-outs cannot show it, so the director asks for
  one composed picture and writes who is where, how each is turned, eyelines, distance, furniture and camera. At most
  two per chapter, the writer's own included; it is placed so nothing clears it before a line shows it.
- **Blocking** is part of applying a plan (`validate.tidy_stage`): one person per position, three on stage, and the
  person needed again latest makes room.
- Player and contract: a sprite is drawn at its stature (`--stature` in the player; `scale` on the character entry of
  a 2.1 scene state, absent when 1). A kneeling figure is no longer stretched to a standing figure's height.

Limits: a performance sprite stands alone, so it cannot lean on a painted desk or hold another person: that is what
the illustration is for. Seated and fallen figures have no chair or floor under them and rely on the background's open
lower third. Whether a painted performance matches its brief is judged by the art check and by eye, not measured.

## 10. The Sound Director: sound that follows the story (owner's third brief, same day)

The owner's instruction: a Sound Director beside the story, acting and scene directors, working from the same beats;
sound follows the story's emotional state and reinforces the acting; adaptive but not constantly reactive; intensity
is dramatic energy, never loudness. Built into the existing audio direction (`story/audio_direction.py`), not beside it.

- **Emotional timeline.** Each chapter's plan starts with 4 to 8 `timeline` beats: what happens, what the reader
  should feel or expect (which may differ from the protagonist), what she feels, and an intensity 0-100.
- **Three levels of response.** Minor shift: a cue of kind `intensity` keeps the track and changes its intensity.
  Major change: a new `music` mood with a fade and an intensity. Critical moment: `silence`, an `accent`, or both, at
  most twice a chapter. At most three moods per chapter, never a new one within 300 words of the last.
- **The same beats as the acting.** The planner sees, on each line, what the acting and scene directors put there
  (`on_stage_now`: a full-body performance, a move, an object shown, a stage shake, a light change, an illustration)
  and the sounds staging already plays (`already_heard`), and is told to give a heard, meaningful action its sound and
  to leave small gestures silent.
- **Layered music.** A staged story's music loops are rendered with their layers kept (`stems`: harmony, melody, bass,
  drums, sometimes arp and counter). The player starts the layers on the same sample and intensity decides which are
  in: harmony always; the other layers the tune has, in the order melody, bass, counter, arp, drums, share the range
  15 to 85 in equal spans and each fades in across its own (melody and bass only: melody 15 to 50, bass 50 to 85). A
  layer eases over about two seconds and never switches. With no intensity set everything plays, as the mix. Without
  layers (older stories, a page opened from disk, no Web Audio) the mixed loop plays exactly as before.
- **Character motifs.** `accent` with `what: motif:<character id>` plays that person's short musical signature: one
  phrase, their own instrument (by cast order), darker for an antagonist; asked for at a first entrance and when they
  change the scene, at most twice a chapter each.
- **Review.** `flat_intensity` (the timeline never moves 20 points), `timeline_unused`, `intensity_churn` (two changes
  within 100 words), `motif_overused`, `flat_ending` (nothing marks the last beat), plus the earlier budget rules.
- **Reading pace.** Nothing depends on timing: every cue belongs to a line; the music still rests after two passes.
- **Contract 2.1.** A scene state's `audio.music` may carry `intensity`; an audio asset may carry `stems` (role to
  variants, each the mix's length); a release that uses intensity requires `audio.adaptive@1`.

Limits. The motif does not yet change treatment with the scene (the same phrase every time). Intensity moves layers
of one loop; it does not rewrite harmony, so "the warm theme turning dissonant" is a mood change, not an intensity
change. Nothing here listens: whether a transition feels right is for a person with headphones. Phones need testing
for Web Audio start-up after the first tap and for memory with four moods decoded at once.
