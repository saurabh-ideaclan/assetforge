"""Staging direction (docs/narrative/30): character moves, props with their sound, stage effects and light. The plan is
cleaned to what a chapter can perform, written into the chapter without touching its words, kept apart from the audio
cues, turned into prop pictures and sounds by the manifest, played by the player, and compiled as contract 2.1 (while a
story without staging stays 2.0)."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import get_args

import pytest

from assetforge.core.catalog import Library
from assetforge.core.models import AssetType
from assetforge.story import audio_direction as ad
from assetforge.story import contract, staging, steps
from assetforge.story import contract_models as cm
from assetforge.story.assets import manifest, produce
from assetforge.story.lint import lint_scene
from assetforge.story.models import Effect, Light, Move, Node, core, weave
from assetforge.story.project import StoryProject
from conftest import run_cli
from test_story_contract import load, stock

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "kite-season"
PLAYER = Path(__file__).resolve().parents[1] / "src" / "assetforge" / "exporters" / "vn_player" / "index.html"


@pytest.fixture
def kite(tmp_path: Path) -> StoryProject:
    shutil.copytree(SAMPLE, tmp_path / "kite")
    return StoryProject(tmp_path / "kite")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASSETFORGE_ENABLE_FAKE_PROVIDER", "1")


def beat(**fields: object) -> staging.Beat:
    return staging.Beat(**{"purpose": "test", **fields})  # type: ignore[arg-type]


def roof_plan() -> staging.PlanAnswer:
    """Beats for the sample's first chapter (see `staging.lines`: 2 show ira, 3 ira speaks, 4 show ravi, 5 narration,
    6 choice, 7 ira speaks, 8 narration, 12 ira's last line on the roof, 13 the move to the shop)."""
    return staging.PlanAnswer(summary="test", beats=[
        beat(id="kite", kind="prop", at=1, prop="broken_kite", name="Ira's kite", look="A paper fighter kite, its bamboo spine snapped in two",
             cue="kite_snap", recipe="wood_break", sound="a thin bamboo strip snapping"),
        beat(id="ira_in", kind="act", at=3, character="ira", move="enter_right"),  # belongs to her `show`, one node earlier
        beat(id="ravi_flinch", kind="act", at=5, character="ravi", move="recoil", expression="nervous"),
        beat(id="ghost", kind="act", at=5, character="dsouza", move="hop"),  # not on the roof
        beat(id="ira_no", kind="act", at=7, character="ira", move="shake", expression="angry"),  # her own line keeps its face
        beat(id="ravi_face", kind="act", at=8, character="ravi", move="tilt", expression="furious"),  # no such face
        beat(id="ira_leaves", kind="act", at=8, character="ira", move="exit_left"),  # nobody leaves there
        beat(id="nothing", kind="prop", at=8, prop="mystery"),  # no look for the painter
        beat(id="phone", kind="prop", at=8, prop="phone", name="Ira's phone", look="A scratched blue phone", stay=True,
             cue="phone_buzz", recipe="phone_ring", sound="a phone ringing in a pocket", loop=True),
        beat(id="gust", kind="effect", at=8, effect="shake"),
        beat(id="phone_off", kind="put_away", at=11, prop="phone"),
        beat(id="again", kind="put_away", at=12, prop="phone"),  # already put away
        beat(id="dusk", kind="light", at=12, light="dim"),
    ])  # fmt: skip


def test_the_vocabulary_is_the_same_in_the_script_the_contract_and_the_player() -> None:
    player = PLAYER.read_text()
    table = player[player.index("const MOVES = {"):player.index("const ARRIVE")]
    assert set(re.findall(r"^\s+(\w+):\s*\{ ms", table, re.M)) == set(get_args(Move)) == set(cm.MOVES) == set(staging.MOVES)
    effects = player[player.index("const EFFECTS = {"):player.index("function effect(")]
    assert set(re.findall(r"^\s+(\w+): \(\)", effects, re.M)) == set(get_args(Effect)) == set(cm.EFFECTS) == set(staging.EFFECTS)
    assert {f"l-{name}" for name in cm.LIGHTING} <= set(re.findall(r"\.(l-\w+) \{", player))
    assert set(get_args(Light)) == {"normal", *cm.LIGHTING} == set(staging.LIGHTS)


def test_a_plan_is_cleaned_to_what_the_chapter_can_perform(kite: StoryProject) -> None:
    scene = kite.load_scene("s_roof")
    cleaned, notes = staging.clean(roof_plan(), scene, kite.load("cast"))
    by = {b.id: b for b in cleaned.beats}
    assert set(by) == {"kite", "ira_in", "ravi_flinch", "ira_no", "ravi_face", "phone", "gust", "phone_off", "dusk"}
    assert by["ira_in"].at == 2  # the entrance moved to the node that brings her on
    assert by["ravi_flinch"].expression == "nervous" and by["ira_no"].expression is None and by["ravi_face"].expression is None
    assert by["kite"].recipe == "wood_break" and by["kite"].cue == "kite_snap" and by["phone"].loop and by["phone"].stay
    dropped = " ".join(notes)
    for gone in ("ghost", "ira_leaves", "nothing", "again"):
        assert f"{gone}:" in dropped


def test_beats_are_written_into_the_chapter_and_its_words_stay(kite: StoryProject) -> None:
    before = kite.load_scene("s_roof")
    cleaned, _ = staging.clean(roof_plan(), before, kite.load("cast"))
    staging.save(kite, staging.StagePlan(scene="s_roof", beats=cleaned.beats))
    result = staging.apply(kite, "s_roof")
    scene = kite.load_scene("s_roof")
    assert result["applied"] == 9 and result["props"] == ["broken_kite", "phone"]
    words = lambda nodes: [(n.kind, n.speaker, n.text, n.expression) for n in core(nodes) if n.kind in ("say", "narrate")]  # noqa: E731
    assert words(scene.nodes) == words(before.nodes) and scene.nodes[-1].kind == before.nodes[-1].kind
    own = core(scene.nodes)
    assert own[2].kind == "show" and own[2].move == "enter_right" and own[7].move == "shake"  # a move rides on its line
    staged = [n for n in scene.nodes if n.staged]
    flinch = next(n for n in staged if n.kind == "show")
    assert (flinch.character, flinch.expression, flinch.move) == ("ravi", "nervous", "recoil")  # a listener's silent beat
    at = scene.nodes.index(flinch)
    assert scene.nodes[at + 1].kind == "narrate"  # right in front of the line it reacts to
    props = [n for n in staged if n.kind == "prop"]
    assert [(n.prop, n.stay, n.stop) for n in props] == [("broken_kite", False, None), ("phone", True, None), (None, False, "phone")]
    sounds = [n for n in staged if n.kind == "sfx"]
    assert [(n.cue, n.loop, n.stop) for n in sounds] == [("kite_snap", False, None), ("phone_buzz", True, None), (None, False, "phone_buzz")]
    assert "wood break" in sounds[0].text and [n.effect or n.light for n in staged if n.kind == "fx"] == ["shake", "dim"]
    assert {p.id for p in staging.load_props(kite).values()} == {"broken_kite", "phone"}
    # applying again changes nothing; removing takes every beat out
    staging.apply(kite, "s_roof")
    assert kite.load_scene("s_roof").nodes == scene.nodes
    staging.remove(kite, "s_roof")
    bare = kite.load_scene("s_roof")
    assert not any(n.staged or n.move for n in bare.nodes) and len(bare.nodes) == len(before.nodes)


def test_a_looping_sound_stops_when_a_one_box_prop_leaves(kite: StoryProject) -> None:
    scene = kite.load_scene("s_roof")
    plan = staging.StagePlan(scene="s_roof", beats=[beat(id="pen", kind="prop", at=7, prop="pen", look="A steel dip pen", cue="pen_scratch",
                                                         recipe="pen_scratch", sound="a nib scratching", loop=True)])  # fmt: skip
    out = staging._weave(scene, plan).nodes
    kinds = [(n.kind, n.cue, n.stop) for n in out if n.staged]
    assert kinds == [("prop", None, None), ("sfx", "pen_scratch", None), ("sfx", None, "pen_scratch")]
    start, stop = (i for i, n in enumerate(out) if n.staged and n.kind == "sfx")
    assert [n.kind for n in out[start + 1:stop]] == ["say"]  # it scratches for exactly the box the pen is shown with


def test_audio_cues_and_staging_keep_out_of_each_others_way(kite: StoryProject) -> None:
    cleaned, _ = staging.clean(roof_plan(), kite.load_scene("s_roof"), kite.load("cast"))
    staging.save(kite, staging.StagePlan(scene="s_roof", beats=cleaned.beats))
    staging.apply(kite, "s_roof")
    staged = [n for n in kite.load_scene("s_roof").nodes if n.staged]
    ad.save(kite, ad.AudioPlan(scene="s_roof", cues=[ad.Cue(id="wind", kind="ambience", what="s_roof", purpose="the roof", at=0),
                                                    ad.Cue(id="bell", kind="sfx", what="bell", text="a school bell", purpose="lunch", at=5)]))  # fmt: skip
    ad.apply(kite, "s_roof")
    scene = kite.load_scene("s_roof")
    assert [n for n in scene.nodes if n.staged] == staged  # every beat survived the audio pass
    bell = next(i for i, n in enumerate(scene.nodes) if n.why and n.kind == "sfx")
    assert [n.kind for n in scene.nodes[bell + 1:bell + 3]] == ["show", "narrate"]  # sound, then what is seen, then the line
    staging.apply(kite, "s_roof")  # and the audio cues survive a staging pass, on the same lines
    again = kite.load_scene("s_roof")
    assert [n for n in again.nodes if n.why] == [n for n in scene.nodes if n.why] and again.nodes == scene.nodes
    # `weave` numbers inserts against the chapter's own nodes only
    nodes = [Node(kind="sfx", cue="a", why="x"), Node(kind="narrate", text="one"), Node(kind="fx", effect="shake", staged="y"), Node(kind="narrate", text="two")]
    out = weave(nodes, {1: [Node(kind="sfx", cue="b", why="z")]}, own="why")
    assert [(n.kind, n.cue or n.effect or n.text) for n in out] == [("narrate", "one"), ("sfx", "b"), ("fx", "shake"), ("narrate", "two")]


def test_the_opening_of_chapter_one_may_not_sit_still(kite: StoryProject) -> None:
    talk = [Node(kind="say", speaker="ira", text=f"Line {i}.") for i in range(14)]
    still = kite.load_scene("s_roof").model_copy(update={"nodes": [*talk, Node(kind="jump", goto="s_beach")]})
    report = staging.opening_report(still, 1)
    assert report["longest_still"] == 13 and {i["code"] for i in report["issues"]} == {"static_opening", "thin_opening"}
    assert not staging.opening_report(still.model_copy(update={"nodes": still.nodes[:5] + still.nodes[-1:]}), 3)["issues"]
    lint = lint_scene(still, kite.config, 1)
    assert any(i["code"] == "static_opening" and i["level"] == "warning" for i in lint["issues"])
    assert not any(i["code"] == "static_opening" for i in lint_scene(still, kite.config, 2)["issues"])
    moves = ["hop", "nod", "shake", "tilt", "lean_in", "recoil", "rise"]
    alive = staging.StagePlan(scene="s_roof", beats=[beat(id=f"m{i}", kind="act", at=i, character="ira", move=moves[(i // 2) % 7]) for i in range(1, 14, 2)])
    review = staging.review(alive, still, 1)
    assert not review["opening"]["issues"] and review["counts"]["act"] == 7
    busy = staging.StagePlan(scene="s_roof", beats=[beat(id=f"f{i}", kind="effect", at=i, effect="flash") for i in range(6)]
                             + [beat(id=f"h{i}", kind="act", at=i, character="ira", move="hop") for i in range(6)])  # fmt: skip
    codes = {i["code"] for i in staging.review(busy, still, 1)["issues"]}
    assert {"effect_spam", "flashes_close", "move_tic"} <= codes


def test_staging_is_part_of_writing_for_every_new_story(lib: Library, tmp_path: Path, fake: None) -> None:
    project = steps.init(tmp_path / "s", title="Fog", premise="An apprentice uncovers smugglers.", scenes=4, endings=2, provider="fake")
    assert project.config.staging is True  # `init` turns it on; nobody has to remember a step
    ctx = steps.Ctx(lib, project)
    steps.world(ctx), steps.cast(ctx), steps.outline(ctx)
    result = steps.write(ctx, workers=1)
    tasks = [c for c in ctx.calls if c["task"].startswith("staging.")]
    assert tasks and all(c["choice"]["kind"] == "staging" for c in tasks)
    rows = result["staging"]["chapters"]
    assert all(r["planned"] for r in rows) and staging.unstaged(project) == []
    first = rows[0]["scene"]
    scene = project.load_scene(first)
    assert any(n.move in ("enter_left", "enter_right") for n in scene.nodes)  # the offline director brings someone on
    assert json.loads((project.root / "script.json").read_text())["scenes"]  # and the assembled script carries the beats
    calls = len(ctx.calls)
    again = staging.direct(ctx)  # nothing to plan while the words are the same
    assert len(ctx.calls) == calls and not any(r["planned"] for r in again["chapters"])
    assert [r["chapter"] for r in again["chapters"]] == sorted(r["chapter"] for r in again["chapters"])
    assert staging.view(project, first)["strip"]
    # a rewritten chapter is staged again, for its new words, and its backup is still the version before the rewrite
    before = project.scene_path(first).read_text()
    revised = steps.refine(ctx, first, "more tension")
    assert Path(revised["backup"]).read_text() == before
    assert [r["scene"] for r in revised["staging"]["chapters"]] == [first] and staging.unstaged(project) == []
    assert staging.load(project, first).text_hash == staging.text_hash(project.load_scene(first))
    # taken out by hand, the chapter is reported until it is staged again: a release never falls back silently
    staging.remove(project, first)
    plan = staging.load(project, first)
    staging.save(project, plan.model_copy(update={"applied_at": None}))
    assert staging.unstaged(project) == [first]
    assert any(f.code == "unstaged_chapter" and f.where == first for f in contract.gather(lib, project).findings)
    # a story made before staging existed is never staged by the pipeline
    old = steps.init(tmp_path / "old", title="Tide", premise="A porter keeps a secret.", scenes=4, endings=2, provider="fake", staging=False)
    old.save("config", old.config.model_copy(update={"staging": None}))
    old_ctx = steps.Ctx(lib, old)
    steps.world(old_ctx), steps.cast(old_ctx), steps.outline(old_ctx)
    assert "staging" not in steps.write(old_ctx, workers=1) and not any(c["task"].startswith("staging.") for c in old_ctx.calls)
    assert not any(n.staged or n.move for s in old.load("script").scenes for n in s.nodes)


def test_props_become_pictures_and_their_sounds_are_made(lib: Library, kite: StoryProject, tmp_path: Path, fake: None) -> None:
    cleaned, _ = staging.clean(roof_plan(), kite.load_scene("s_roof"), kite.load("cast"))
    staging.save(kite, staging.StagePlan(scene="s_roof", beats=cleaned.beats))
    staging.apply(kite, "s_roof")
    items = {i.key: i for i in manifest(kite.load("script"), kite.config, kite.load("world"))}
    prop = items["vn/kite-season/prop/broken_kite"]
    assert prop.group == "prop" and prop.request.type == AssetType.OBJECT and prop.request.transparent and prop.request.aspect == "1:1"
    assert "snapped in two" in prop.request.description and "no hand" in prop.request.description
    assert {"vn/kite-season/prop/phone", "vn/kite-season/sfx/kite_snap", "vn/kite-season/sfx/phone_buzz"} <= set(items)
    made = produce(lib, kite, only=["props", "sfx"], image_provider="fake")
    states = {r["key"]: r.get("state") or r.get("status") for r in made["items"]}
    assert states["vn/kite-season/prop/broken_kite"] not in ("failed", "blocked") and states["vn/kite-season/sfx/phone_buzz"] not in ("failed", "blocked")


def test_a_staged_story_compiles_as_contract_2_1(lib: Library, kite: StoryProject, tmp_path: Path) -> None:
    cleaned, _ = staging.clean(roof_plan(), kite.load_scene("s_roof"), kite.load("cast"))
    staging.save(kite, staging.StagePlan(scene="s_roof", beats=cleaned.beats))
    staging.apply(kite, "s_roof")
    stock(lib, kite, tmp_path)
    report = contract.compile_release(lib, kite)
    assert report.status == "created", report.findings
    directory = contract.release_dir(kite, report.release_id)
    assert contract.validate_release(directory) == []
    loaded = load(directory)
    release, chapters = loaded["release"], loaded["chapters"]
    assert release["schemaVersion"] == "2.0" and release["requires"] == {
        "minEngineVersion": "2.1.0", "capabilities": ["graph.branching@1", "scene.layers@1", "audio.mix@1", "stage.acting@1",
                                                      "stage.effects@1", "stage.lighting@1", "stage.props@1"]}  # fmt: skip
    one = chapters["ch1"]  # the staged roof scene is in chapter 1
    roof = one["presentation"]
    assert roof["schemaVersion"] == "2.1" and one["graph"]["schemaVersion"] == "2.0"
    assert chapters["ch2"]["presentation"]["schemaVersion"] == "2.0"  # a chapter without staging is untouched
    events = {e["id"]: e for cue in roof["cues"].values() for e in cue["events"]}
    moves = {(e["characterId"], e["move"]) for e in events.values() if e["type"] == "move"}
    assert {("ira", "enter_right"), ("ravi", "recoil"), ("ira", "shake")} <= moves
    assert [e["effect"] for e in events.values() if e["type"] == "effect"] == ["shake"]
    assert all(e["trigger"] == "onNodeEnter" and e["resumePolicy"] == "suppress" for e in events.values())
    states = [roof["scenes"][roof["cues"][n["presentationRef"]]["scene"]] for n in one["graph"]["nodes"] if "presentationRef" in n]
    cards = [s for s in states if any(p["propId"] == "broken_kite" for p in s.get("props", []))]
    assert cards and all(p["mode"] == "card" and p["asset"] == "prop.broken_kite" for s in cards for p in s["props"] if p["propId"] == "broken_kite")
    held = [s for s in states if any(p == {"propId": "phone", "asset": "prop.phone", "mode": "held"} for p in s.get("props", []))]
    assert len(held) >= 2 and any(s.get("lighting") == "dim" for s in states) and any("props" not in s for s in states)
    assert one["assets"]["assets"]["prop.phone"]["type"] == "image"
    assert "prop.broken_kite" in one["downloads"]["profiles"]["standard"]["assets"]
    # the catalog entry carries the engine the release needs, so an app that is too old keeps what it has
    assert contract.release_objects(directory)[0]["requires"]["minEngineVersion"] == cm.STAGING_ENGINE
    # a presentation that uses staging but calls itself 2.0 is refused, and so is a release that does not ask for it
    doc = dict(roof, schemaVersion="2.0")
    assert any(i.code == "staging_version" for i in contract._check_presentation(doc, one["assets"], "ch1"))
    assert cm.staging_used(chapters["ch2"]["presentation"]) == set()


def test_cli_stage(lib: Library, tmp_path: Path, fake: None, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "s"
    project = steps.init(root, title="Fog", premise="An apprentice uncovers smugglers.", scenes=4, endings=2, provider="fake")
    ctx = steps.Ctx(lib, project)
    steps.world(ctx), steps.cast(ctx), steps.outline(ctx), steps.write(ctx, workers=1)
    code, out, _ = run_cli(capsys, "story", "stage", "--dir", str(root), "--json")
    assert code == 0 and out["status"] == "ok" and out["chapters"] and all("counts" in r for r in out["chapters"])
    first = out["chapters"][0]["scene"]
    assert (root / "staging" / f"{first}.json").exists()
    code, out, _ = run_cli(capsys, "story", "stage", "--dir", str(root), "--scene", first, "--remove", "--json")
    assert code == 0 and out["removed"] == [first]
    assert not any(n.staged or n.move for n in StoryProject(root).load_scene(first).nodes)
    assert json.loads((root / "script.json").read_text())["scenes"]


def test_the_writer_is_told_how_people_look_and_how_a_story_opens(kite: StoryProject) -> None:
    from assetforge.story import prompts

    world, cast, outline = kite.load("world"), kite.load("cast"), kite.load("outline")
    first = next(s for s in outline.scenes if s.id == outline.start)
    later = next(s for s in outline.scenes if s.id != outline.start)
    opening = prompts.scene_prompt(kite.config, world, cast, outline, first, [], part=1, parts=4)
    on_stage = next(c for c in cast.characters if c.id in first.characters)
    assert on_stage.look in opening and cast.locations[0].description in opening  # the pictures are painted from these
    assert "LOOKS ARE FIXED" in opening and "WRITE FOR THE STAGE" in opening and "THE FIRST MINUTE OF THE STORY" in opening
    assert "THE FIRST MINUTE" not in prompts.scene_prompt(kite.config, world, cast, outline, first, [], part=2, parts=4)
    assert "THE FIRST MINUTE" not in prompts.scene_prompt(kite.config, world, cast, outline, later, ["what came before"], part=1, parts=4)
    assert "applies the pressure" in prompts.outline_prompt(kite.config, world, cast)


def test_art_and_a_playable_export_work_from_the_chapters_written_so_far(lib: Library, tmp_path: Path, fake: None) -> None:
    from assetforge.exporters.vn import export_story

    project = steps.init(tmp_path / "s", title="Fog", premise="An apprentice uncovers smugglers.", scenes=4, endings=2, provider="fake")
    ctx = steps.Ctx(lib, project)
    steps.world(ctx), steps.cast(ctx), steps.outline(ctx)
    first = project.load("outline").start
    result = steps.write(ctx, only=[first], workers=1)
    assert result["assembled"] is False and result["missing_scenes"] and not project.has("script")
    assert result["staging"]["chapters"][0]["scene"] == first  # one written chapter is staged like any other
    script = project.working_script()
    assert [s.id for s in script.scenes] == [first]
    made = produce(lib, project, only=["chars", "bg", "props"], image_provider="fake")
    keys = {r["key"] for r in made["items"]}
    assert any("/char/" in k for k in keys) and any("/bg/" in k for k in keys)
    out = export_story(lib, project, tmp_path / "build")
    story = json.loads((tmp_path / "build" / "story.json").read_text())
    assert [s["id"] for s in story["script"]["scenes"]] == [first] and Path(out["player"]).exists()
    empty = steps.init(tmp_path / "e", title="Empty", premise="Nothing is written here yet.", provider="fake")
    with pytest.raises(Exception, match="Nothing is written yet"):
        empty.working_script()


def test_blocking_keeps_one_person_per_position_and_three_on_stage() -> None:
    from assetforge.story.validate import tidy_stage

    show = lambda who, pos=None: Node(kind="show", character=who, position=pos)  # noqa: E731
    say = lambda who: Node(kind="say", speaker=who, text="Line.")  # noqa: E731
    fine = [show("a", "left"), say("a"), show("b", "right"), say("b"), say("c")]
    assert tidy_stage(fine) == (fine, [])  # nothing to do: nothing changes
    nodes, fixes = tidy_stage([show("a", "left"), show("b", "left"), say("a"), say("b"), show("c"), say("c"), show("d", "right")], mark="made room")
    assert nodes[1].position == "center" and "left is a's place" in fixes[0]
    hide = next(n for n in nodes if n.kind == "hide")
    assert hide.character == "a" and hide.staged == "made room"  # nobody is needed again: the longest silent leaves
    again, _ = tidy_stage([show("a", "left"), say("a"), say("b"), say("c"), show("d"), say("a"), say("c")])
    assert next(n for n in again if n.kind == "hide").character == "b"  # a and c speak next, so b makes room
    assert nodes[-1].character == "d" and nodes[-1].position == "left"  # d takes the place that was freed
    after_move, _ = tidy_stage([show("a", "left"), Node(kind="place", location="x"), show("b", "left")])
    assert after_move[-1].position == "left"  # a new place is an empty stage


def test_a_full_body_performance_is_planned_painted_and_drawn_at_its_own_height(lib: Library, kite: StoryProject, tmp_path: Path) -> None:
    scene = kite.load_scene("s_roof")
    answer = staging.PlanAnswer(summary="test", beats=[
        beat(id="ira_kneels", kind="perform", at=3, character="ira", performance="kneels_over_the_kite", stature="kneeling", hold=1,
             body="Kneeling on both knees in three-quarter view, bent over, both hands spread above the ground, head down"),
        beat(id="ira_again", kind="perform", at=7, character="ira", performance="kneels_over_the_kite"),  # reused: no brief needed
        beat(id="nobody", kind="perform", at=3, character="dsouza", performance="looms", body="Looming"),  # not on the roof
        beat(id="no_body", kind="perform", at=5, character="ravi", performance="steps_back"),  # a new one needs a body
        beat(id="a_face", kind="perform", at=5, character="ravi", performance="nervous", body="Nervous"),  # that is a face already
        beat(id="handover", kind="illustration", at=8, cg="kite_in_two_hands", picture="Ira holds the two halves of the kite out to Ravi, who cannot look at them"),
        beat(id="second", kind="illustration", at=10, cg="another", picture="Another picture"),
        beat(id="third", kind="illustration", at=11, cg="too_many", picture="One too many"),
    ])  # fmt: skip
    cleaned, notes = staging.clean(answer, scene, kite.load("cast"))
    assert [b.id for b in cleaned.beats] == ["ira_kneels", "ira_again", "handover", "second"]
    assert cleaned.beats[0].performance == "kneels_over_the_kite" and len(notes) == 4
    staging.save(kite, staging.StagePlan(scene="s_roof", beats=cleaned.beats))
    staging.apply(kite, "s_roof")
    ira = next(c for c in kite.load("cast").characters if c.id == "ira")
    assert [(p.id, p.stature) for p in ira.performances] == [("kneels_over_the_kite", "kneeling")] and ira.stature("kneels_over_the_kite") == 0.64
    nodes = kite.load_scene("s_roof").nodes
    shows = [(n.expression, n.staged) for n in nodes if n.staged and n.kind == "show" and n.character == "ira"]
    assert shows[0][0] == "kneels_over_the_kite" and shows[1] == ("sad", "ira stands as before")  # held one box, then back
    picture = next(i for i, n in enumerate(nodes) if n.kind == "cg" and n.staged)
    assert nodes[picture + 1].kind in ("say", "narrate", "choice")  # nothing clears the illustration before a line shows it
    assert not [i for i in lint_scene(kite.load_scene("s_roof"), kite.config, 1)["issues"] if i["code"] in ("hidden_cg", "unknown_expression")]
    item = next(i for i in manifest(kite.load("script"), kite.config, kite.load("world")) if i.key.endswith("/char/ira/kneels_over_the_kite"))
    assert item.request.aspect == "1:1" and item.request.transparent and "head to feet" in item.request.description
    assert "Kneeling on both knees" in item.request.description and item.refs == ["vn/kite-season/char/ira/neutral"]
    stock(lib, kite, tmp_path)
    report = contract.compile_release(lib, kite)
    assert report.status == "created" and contract.validate_release(contract.release_dir(kite, report.release_id)) == []
    roof = load(contract.release_dir(kite, report.release_id))["chapters"]["ch1"]["presentation"]
    kneeling = [c for s in roof["scenes"].values() for c in s["characters"] if c["asset"] == "char.ira.kneels_over_the_kite"]
    assert kneeling and all(c["scale"] == 0.64 for c in kneeling) and roof["schemaVersion"] == "2.1"
    assert all("scale" not in c for s in roof["scenes"].values() for c in s["characters"] if c["asset"] != "char.ira.kneels_over_the_kite")
    assert "const STATURE = { standing: 1, bowed: .86, seated: .74, kneeling: .64, fallen: .42 }" in PLAYER.read_text()
