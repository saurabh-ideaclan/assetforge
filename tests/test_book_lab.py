"""The Fablewood Art Lab with the offline providers: a spec, a run of one scene in every style, the reviewer's
weighted score, every iteration kept, verdicts only from a person, the API and its media."""

from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

import pytest
import yaml

from assetforge.book import lab, styles
from assetforge.core.catalog import Library
from assetforge.errors import InvalidInputError, NotFoundError

SPEC = """
version: 3
styles:
  FW-01: {name: Clear Narrative Cartoon, direction: Clean 2D cartoon., avoid: [gloss], test: "Emotions read?"}
  FW-02: {name: Textured Story Cartoon, direction: Gouache texture., avoid: [mud]}
hero: {id: ada, identifiers: [dark curly hair, yellow rain boots]}
avoid_everywhere: [lettering]
scenes:
  A: {name: Observation, folder: scene_A_observation, brief: A girl finds a leaf on a puddle., tests: [clarity]}
  C: {name: Problem, hero: false, brief: A rabbit and three planks.}
showcase: {FW-01: A, FW-02: C}
review:
  checks: [anatomy, object recognition]
  rubric: {readability: 60, craftsmanship: 40}
"""


@pytest.fixture
def labroot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ASSETFORGE_ENABLE_FAKE_PROVIDER", "1")
    root = tmp_path / "art_lab"
    root.mkdir()
    (root / "spec.yaml").write_text(SPEC)
    return root


def test_run_review_iterate_and_verdicts(lib: Library, labroot: Path) -> None:
    assert lab.register(lib.paths.home, labroot) == labroot.resolve() and lab.lab_root(lib.paths.home) == labroot.resolve()
    out = lab.run(lib, labroot, "A", image_provider="fake", text_provider="fake")
    ids = [r["id"] for r in out["items"]]
    assert ids == ["A-FW-01-i1", "A-FW-02-i1"] and all(r["review"] == 50.0 for r in out["items"]), out
    st = lab.state(labroot)
    first = st["items"][0]
    assert (labroot / first["image"]).is_file() and first["image"].startswith("benchmarks/scene_A_observation/")
    assert "Clean 2D cartoon." in first["prompt"] and "A girl finds a leaf" in first["prompt"] and "lettering" in first["prompt"]
    assert first["decision"] is None and first["review"]["fix"]["keep"]  # nothing approved by code
    log = json.loads((labroot / "generation_logs" / "A-FW-01-i1.json").read_text())
    assert log["spec_version"] == 3 and log["review"]["total"] == 50.0

    again = lab.run(lib, labroot, "A", ["FW-01"], image_provider="fake", fix={"FW-01": "Smaller eyes."}, review_after=False)
    assert [r["id"] for r in again["items"]] == ["A-FW-01-i2"]
    items = {i["id"]: i for i in lab.state(labroot)["items"]}
    assert (labroot / items["A-FW-01-i1"]["image"]).is_file()  # iteration 1 kept
    assert "Revision for this iteration: Smaller eyes." in items["A-FW-01-i2"]["prompt"]

    entry = lab.set_verdict(labroot, "A-FW-01-i1", verdict="refine", rating=4, comment="eyes too big")
    assert entry["verdict"] == "refine" and entry["rating"] == 4
    assert lab.state(labroot)["items"][0]["decision"]["comment"] == "eyes too big"
    with pytest.raises(InvalidInputError):
        lab.set_verdict(labroot, "A-FW-01-i1", verdict="ship it")
    with pytest.raises(NotFoundError):
        lab.set_verdict(labroot, "nope", verdict="approve")


def test_showcase_paints_each_style_in_its_own_scene(lib: Library, labroot: Path) -> None:
    out = lab.showcase(lib, labroot, image_provider="fake", text_provider="fake")
    assert [r["id"] for r in out["items"]] == ["A-FW-01-i1", "C-FW-02-i1"]
    items = {i["id"]: i for i in lab.state(labroot)["items"]}
    assert "The girl, exactly" not in items["C-FW-02-i1"]["prompt"] and "The girl, exactly" in items["A-FW-01-i1"]["prompt"]
    assert lab.state(labroot)["showcase"] == {"FW-01": "A", "FW-02": "C"}


def test_prompts_never_carry_franchise_names(labroot: Path) -> None:
    spec = lab.load_spec(labroot)
    spec["styles"]["FW-01"]["direction"] = "Like Bluey."
    with pytest.raises(InvalidInputError):
        lab.prompt_for(spec, "FW-01", "A")
    assert lab.weighted(spec, {"readability": 10, "craftsmanship": 0}) == 60.0


def test_the_real_fablewood_spec_parses() -> None:
    real = Path("/Users/sumansaurabh/IdeaClan/Apps/Fablewood/art_lab")
    if not (real / "spec.yaml").exists():
        pytest.skip("Fablewood art_lab not on this machine")
    spec = lab.load_spec(real)
    assert len(spec["styles"]) == 5 and sum(spec["review"]["rubric"].values()) == 100
    for style in spec["styles"]:
        lab.prompt_for(spec, style, "A")  # no franchise name reaches a prompt


def test_lab_api(home: Path, labroot: Path) -> None:
    from assetforge.app.api import router
    from assetforge.app.server import AppServer
    from test_ui_server import call, jcall

    srv = AppServer(home, router, token="secret")
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        assert jcall(srv, "/api/lab")[1]["registered"] is False
        with Library(home) as lib:
            lab.register(home, labroot)
        status, started = jcall(srv, "/api/lab/run", method="POST", body={"scene": "A", "styles": ["FW-02"], "image_provider": "fake",
                                                                "text_provider": "fake"})
        assert status == 200
        deadline = time.time() + 60
        while time.time() < deadline:
            task = jcall(srv, f"/api/tasks/{started['task_id']}")[1]["task"]
            if task["state"] not in ("queued", "running"):
                break
            time.sleep(0.1)
        assert task["state"] == "succeeded", task
        _, d = jcall(srv, "/api/lab")
        item = d["items"][0]
        assert item["id"] == "A-FW-02-i1" and item["review"]["total"] == 50.0
        assert call(srv, f"/lab-media/{item['image']}")[0] == 200
        assert call(srv, "/lab-media/spec.yaml")[0] == 404 and call(srv, "/lab-media/../x")[0] == 404
        _, v = jcall(srv, "/api/lab/verdict", method="POST", body={"item": item["id"], "verdict": "approve"})
        assert v["verdict"] == "approve"
        assert jcall(srv, "/api/lab/run", method="POST", body={"scene": "Z"})[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()
        srv.close_pool()
        shutil.rmtree(labroot / "benchmarks", ignore_errors=True)


def test_style_references_are_only_owner_approved_pictures(lib: Library, labroot: Path) -> None:
    lab.run(lib, labroot, "A", ["FW-01"], image_provider="fake", review_after=False)
    spec_text = (labroot / "spec.yaml").read_text().replace("FW-01: {name:", "FW-01: {references: [A-FW-01-i1], name:")
    (labroot / "spec.yaml").write_text(spec_text)
    spec = lab.load_spec(labroot)
    assert lab.style_references(labroot, spec, "FW-01") == []  # not approved yet: never used
    lab.set_verdict(labroot, "A-FW-01-i1", verdict="approve")
    refs = lab.style_references(labroot, spec, "FW-01")
    assert len(refs) == 1
    lab.run(lib, labroot, "A", ["FW-01"], image_provider="fake", review_after=False)
    second = {i["id"]: i for i in lab.state(labroot)["items"]}["A-FW-01-i2"]
    assert second["references"] == refs and "match their drawing style" in second["prompt"]


def test_current_image_models_are_known() -> None:
    from assetforge.image.providers import gemini, openai

    assert openai.DEFAULT_GENERATE_MODEL.startswith("gpt-image-2.6") and openai._family("gpt-image-2.6-sunburst") == "gpt-image-2.6"
    assert openai._quality("gpt-image-2.6-sunburst", "max") == "max" and openai._flexible_sizes("gpt-image-2.6-flare")
    assert openai.estimate_cost("gpt-image-2.6-sunburst", {"input_tokens_details": {"text_tokens": 100}, "output_tokens": 1000,
                                                          "input_tokens": 100}) is not None  # fmt: skip
    assert gemini.DEFAULT_MODEL == "gemini-nano-banana-3" and gemini.estimate_cost("gemini-nano-banana-3", "2K", 1) == 0.0504


WORLD = """
worlds:
  FW-01:
    title: The Pancakes
    essence: Two siblings make pancakes.
    characters: {mia: A girl with pigtails., theo: A small boy.}
    environment: A sunny kitchen.
    frames:
      - {beat: They tiptoe in., tap: the flour}
      - {beat: Flour everywhere., tap: the cloud}
"""


def test_story_world_sheets_frames_and_lock(lib: Library, labroot: Path) -> None:
    (labroot / "spec.yaml").write_text(SPEC + WORLD)
    with pytest.raises(InvalidInputError):
        lab.world_frames(lib, labroot, "FW-01", image_provider="fake")  # sheets first
    sheets = lab.world_sheets(lib, labroot, "FW-01", image_provider="fake")
    assert [i["id"] for i in sheets["items"]] == ["W-FW-01-mia-i1", "W-FW-01-theo-i1", "W-FW-01-env-i1"]
    frames = lab.world_frames(lib, labroot, "FW-01", image_provider="fake")
    assert [i["id"] for i in frames["items"]] == ["W-FW-01-f1-i1", "W-FW-01-f2-i1"]
    items = {i["id"]: i for i in lab.state(labroot)["items"]}
    env, f1, f2 = items["W-FW-01-env-i1"], items["W-FW-01-f1-i1"], items["W-FW-01-f2-i1"]
    assert f1["references"][0] == env["asset_id"] and f2["references"][0] == f1["asset_id"]  # plate, then the previous frame
    assert items["W-FW-01-mia-i1"]["asset_id"] in f2["references"] and (labroot / f2["image"]).is_file()
    assert "Frame 2 of 4" in f2["prompt"] and "the cloud" in f2["prompt"]
    with pytest.raises(InvalidInputError, match="not approved"):
        lab.lock(labroot, "FW-01")
    for item_id in ("W-FW-01-mia-i1", "W-FW-01-theo-i1", "W-FW-01-env-i1", "W-FW-01-f1-i1", "W-FW-01-f2-i1"):
        lab.set_verdict(labroot, item_id, verdict="approve")
    locked = lab.lock(labroot, "FW-01")
    assert Path(locked["path"]).name == "FW-01.v1.yaml" and locked["references"]["world"]["f2"] == "W-FW-01-f2-i1"
    assert lab.state(labroot)["locks"] == ["FW-01.v1.yaml"] and lab.state(labroot)["worlds"]["FW-01"]["title"] == "The Pancakes"
    test = lab.lock_test(lib, labroot, "FW-01", "A boy flies a kite on a windy beach.", image_provider="fake")
    assert test["state"] == "ready" and (labroot / test["image"]).is_file()
    saved = yaml.safe_load(Path(locked["path"]).read_text())["final_test"]
    assert saved["item"] == test["item"] and saved["verdict"] == "pending owner review"
    painted = {i["id"]: i for i in lab.state(labroot)["items"]}[test["item"]]
    assert "Pancakes" not in painted["prompt"] and "None of the people" in painted["prompt"]
    assert painted["references"] == [env["asset_id"], f1["asset_id"]]  # the empty plate first, few pictures with people


def test_book_paints_from_the_style_lock(lib: Library, labroot: Path, tmp_path: Path) -> None:
    from assetforge.book import art, steps

    (labroot / "spec.yaml").write_text(SPEC + WORLD)
    lab.register(lib.paths.home, labroot)
    lab.world_sheets(lib, labroot, "FW-01", image_provider="fake")
    lab.world_frames(lib, labroot, "FW-01", image_provider="fake")
    for item_id in ("W-FW-01-mia-i1", "W-FW-01-theo-i1", "W-FW-01-env-i1", "W-FW-01-f1-i1", "W-FW-01-f2-i1"):
        lab.set_verdict(labroot, item_id, verdict="approve")
    lab.lock(labroot, "FW-01")
    project = steps.init(tmp_path / "b", title="Pip", idea="A star", pages=4, provider="fake", style="FW-01")
    ctx = steps.Ctx(lib, project)
    steps.run(ctx)
    st = art.style(ctx)
    assert st.lock and st.lock.endswith("FW-01.v1.yaml") and st.refs
    out = art.paint(ctx, image_provider="fake")
    assert out["style_lock"] == st.lock and out["painted"] == 4
    prompt = art.page_prompt(ctx, project.load("pages").pages[1], {}, st, "page")
    assert "How it is drawn" in prompt and "page before" in prompt and not styles.banned_names(prompt)
