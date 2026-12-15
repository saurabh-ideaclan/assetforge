"""The Fablewood Art Lab: test the five style directions on identical benchmark scenes, review every picture, and
keep every iteration, so a person can compare, judge and eventually lock a style (owner's brief, 2026-12-14).

The lab lives in a folder the owner keeps (Fablewood `art_lab/`), registered once per library (`lab init <folder>`):
- `spec.yaml`: styles, scenes, review checks, rubric, phases. People edit it to iterate; this code only reads it.
- `benchmarks/<scene folder>/<style>_i<n>.png`: every iteration, never overwritten.
- `generation_logs/<item>.json`: prompt, model, provider, cost, references, iteration, review.
- `review_gallery/decisions.json`: the owner's verdicts (approve / reject / refine, rating, comment). Never set by code.
- `lab.json`: the index of items, so the gallery can be drawn without reading every log.

Images go through `request.handle` (budget, cost, the library), keyed `lab/<scene>/<style>/i<n>`. The reviewer is a
vision model through the subscription CLIs (no image cost) that names located defects, scores the rubric and writes a
targeted fix: what must change and what must stay.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from assetforge.book import styles as book_styles
from assetforge.core.models import AssetType
from assetforge.errors import AssetForgeError, InvalidInputError, NotFoundError
from assetforge.request import AssetRequest, handle
from assetforge.story.project import write_atomic

REGISTRY = "art_lab.json"  # in the library home: {"root": "<lab folder>"}
VERDICTS = ("approve", "reject", "refine")


# ---------------------------------------------------------------------- the lab folder


def register(home: Path, root: str | Path) -> Path:
    root = Path(root).expanduser().resolve()
    if not (root / "spec.yaml").is_file():
        raise NotFoundError(f"No spec.yaml in {root}", hint="Point at the Fablewood art_lab folder")
    load_spec(root)
    write_atomic(home / REGISTRY, json.dumps({"root": str(root)}, indent=2) + "\n", backup=False)
    return root


def lab_root(home: Path) -> Path:
    path = home / REGISTRY
    if not path.exists():
        raise NotFoundError("No art lab registered for this library", hint="Run `assetforge lab init <art_lab folder>`")
    return Path(json.loads(path.read_text())["root"])


def load_spec(root: Path) -> dict[str, Any]:
    try:
        spec = yaml.safe_load((root / "spec.yaml").read_text())
    except yaml.YAMLError as exc:
        raise InvalidInputError(f"spec.yaml does not parse: {exc}") from exc
    for key in ("styles", "scenes", "hero", "review"):
        if key not in (spec or {}):
            raise InvalidInputError(f"spec.yaml has no `{key}`")
    return spec


def _index(root: Path) -> dict[str, Any]:
    path = root / "lab.json"
    return json.loads(path.read_text()) if path.exists() else {"items": {}}


def _save_index(root: Path, index: dict[str, Any]) -> None:
    write_atomic(root / "lab.json", json.dumps(index, indent=1) + "\n", backup=False)


def decisions(root: Path) -> dict[str, Any]:
    path = root / "review_gallery" / "decisions.json"
    return json.loads(path.read_text()) if path.exists() else {}


# ---------------------------------------------------------------------- prompts


def prompt_for(spec: dict[str, Any], style_id: str, scene_id: str, *, fix: str = "", with_refs: bool = False) -> str:
    """The style's direction and exclusions around the scene brief. Same scene text for every style, so only the
    artistic language differs. Franchise names never get in (they are study notes only)."""
    style, scene, hero = spec["styles"][style_id], spec["scenes"][scene_id], spec["hero"]
    avoid = ", ".join([*style.get("avoid", []), *spec.get("avoid_everywhere", [])])
    recipe = " ".join(style.get("recipe", "").split())
    text = (f"Style ({style['name']}): {' '.join(style['direction'].split())}\n"
            + (f"How it is drawn (follow exactly, it overrides any default illustration look): {recipe}\n" if recipe else "")
            + "\n"
            f"Scene: {' '.join(scene['brief'].split())}\n"
            + (f"Who is who: {scene['cast']}\n" if scene.get("cast") else "")
            + (f"The girl, exactly: {', '.join(hero['identifiers'])}.\n" if scene.get("hero", True) else "")
            + 
            "A wide landscape frame; keep everything important inside the "
            "central 4:3 area. No text, letters or numbers anywhere.\n"
            + ("\nThe reference images are approved pictures in this exact style: match their drawing style precisely (line, "
               "colour, shapes, faces, proportions), but draw this new scene, not theirs.\n" if with_refs else "")
            + (f"\nRevision for this iteration: {fix}\n" if fix else "")
            + (f"\nDraw it in this technique only: {recipe.split('. ')[0]}." if recipe else "")
            + f"\nAvoid: {avoid}.")  # fmt: skip
    if book_styles.banned_names(text):
        raise InvalidInputError(f"The prompt names {book_styles.banned_names(text)}: study notes never go in a prompt")
    return text


# ---------------------------------------------------------------------- generate


def _file(lib: Any, asset_id: str) -> Path:
    path = Path(lib.get_asset(asset_id).path)
    return path if path.is_absolute() else lib.paths.home / path


def style_references(root: Path, spec: dict[str, Any], style_id: str) -> list[str]:
    """The asset ids of the pictures a style lists in `references`, only if a person approved them: the look is
    matched to the owner's own approved art, never to a study frame (those stay study only)."""
    index, verdicts = _index(root), decisions(root)
    out = []
    for item_id in spec["styles"][style_id].get("references") or []:
        item = index["items"].get(item_id)
        if item and item.get("asset_id") and (verdicts.get(item_id) or {}).get("verdict") == "approve":
            out.append(item["asset_id"])
    return out


def run(lib: Any, root: Path, scene_id: str, style_ids: list[str] | None = None, *, image_provider: str | None = None,
        model: str | None = None,
        fix: dict[str, str] | None = None, review_after: bool = True, settings: Any = None,
        text_provider: str | None = None) -> dict[str, Any]:  # fmt: skip
    """One new iteration of `scene` for each style (all by default). `fix` maps style → the revision instruction for
    this iteration (from the reviewer or the owner). Every iteration is kept; nothing is approved."""
    spec = load_spec(root)
    if scene_id not in spec["scenes"]:
        raise InvalidInputError(f"Unknown scene {scene_id!r}", hint=", ".join(spec["scenes"]))
    style_ids = style_ids or list(spec["styles"])
    for s in style_ids:
        if s not in spec["styles"]:
            raise InvalidInputError(f"Unknown style {s!r}", hint=", ".join(spec["styles"]))
    index = _index(root)
    folder = root / "benchmarks" / spec["scenes"][scene_id].get("folder", f"scene_{scene_id}")
    logs = root / "generation_logs"
    folder.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    rows = []
    for style_id in style_ids:
        n = 1 + max((it["iteration"] for it in index["items"].values() if it["scene"] == scene_id and it["style"] == style_id),
                    default=0)  # fmt: skip
        item_id = f"{scene_id}-{style_id}-i{n}"
        refs = style_references(root, spec, style_id)
        prompt = prompt_for(spec, style_id, scene_id, fix=(fix or {}).get(style_id, ""), with_refs=bool(refs))
        gen = spec.get("generation") or {}
        req = AssetRequest(type=AssetType.IMAGE, description=prompt[:400], prompt=prompt, project="fablewood-art-lab",
                           references=refs, model=model or gen.get("model"),
                           key=f"lab/{scene_id.lower()}/{style_id.lower()}/i{n}", aspect="16:9", transparent=False,
                           quality=gen.get("quality", "high"), use_profile=False,
                           provider=image_provider or gen.get("provider") or "auto", reuse_policy="always_generate",
                           name=f"lab_{scene_id}_{style_id}_i{n}", collection="fablewood-art-lab",
                           tags=["art-lab", style_id, f"scene-{scene_id}"], purpose="art lab benchmark")  # fmt: skip
        try:
            result = handle(lib, req, settings=settings)
        except AssetForgeError as exc:
            rows.append({"id": item_id, "state": "failed", "error": exc.to_dict()})
            continue
        made = result.generated or {}
        rel = None
        if result.asset_id:
            src = _file(lib, result.asset_id)
            rel = str((folder / f"{style_id}_i{n}{src.suffix}").relative_to(root))
            shutil.copyfile(src, root / rel)
        item = {"id": item_id, "scene": scene_id, "style": style_id, "iteration": n, "image": rel,
                "asset_id": result.asset_id, "state": result.state, "prompt": prompt, "fix": (fix or {}).get(style_id, ""),
                "provider": made.get("provider"), "model": made.get("model"), "cost_usd": made.get("cost_usd"),
                "references": refs, "spec_version": spec.get("version"), "created": time.time(), "review": None}  # fmt: skip
        index["items"][item_id] = item
        _save_index(root, index)
        _log(root, item)
        rows.append({"id": item_id, "state": result.state, "cost_usd": made.get("cost_usd")})
    if review_after:
        for row in rows:
            if row.get("state") not in ("failed",) and index["items"].get(row["id"], {}).get("image"):
                try:
                    row["review"] = review(lib, root, row["id"], settings=settings, provider=text_provider)["total"]
                except AssetForgeError as exc:
                    row["review_error"] = exc.to_dict()
    return {"scene": scene_id, "items": rows, "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 4)}


def showcase(lib: Any, root: Path, *, image_provider: str | None = None, text_provider: str | None = None,
             settings: Any = None) -> dict[str, Any]:  # fmt: skip
    """Each style in the scene it is made for (spec `showcase`: style → scene), one new iteration each."""
    spec = load_spec(root)
    pairs = spec.get("showcase") or {}
    if not pairs:
        raise InvalidInputError("spec.yaml has no `showcase` (style: scene)")
    items, cost = [], 0.0
    for style_id, scene_id in pairs.items():
        out = run(lib, root, scene_id, [style_id], image_provider=image_provider, text_provider=text_provider,
                  settings=settings)  # fmt: skip
        items += out["items"]
        cost += out["cost_usd"]
    return {"showcase": pairs, "items": items, "cost_usd": round(cost, 4)}


def _log(root: Path, item: dict[str, Any]) -> None:
    write_atomic(root / "generation_logs" / f"{item['id']}.json", json.dumps(item, indent=2) + "\n", backup=False)


# ---------------------------------------------------------------------- review


class Defect(BaseModel):
    check: str = Field(description="Which review check it fails (from the list given)")
    where: str = Field(description="Where in the picture, e.g. 'girl's left hand, lower centre'")
    problem: str = Field(description="What exactly is wrong, concretely")


class Fix(BaseModel):
    change: str = Field(description="Precisely what must change in the next iteration")
    keep: str = Field(description="What must stay exactly as it is")


class Score(BaseModel):
    key: str = Field(description="A rubric key, exactly as given")
    score: int = Field(ge=0, le=10)


class Review(BaseModel):
    seen: str = Field(description="What the picture shows, described plainly before judging")
    defects: list[Defect] = Field(default_factory=list)
    scores: list[Score] = Field(description="Every rubric key scored 0-10")
    strengths: str = ""
    style_fidelity: Literal["yes", "partly", "no"] = Field(description="Does it read as the asked style, distinct "
                                                                       "from a generic AI digital painting?")  # fmt: skip
    fix: Fix


REVIEW_SYSTEM = ("You are the independent visual quality reviewer of a children's picture-book studio. You judge one "
                 "illustration against its brief and its style direction, strictly and concretely. Name each defect "
                 "and where it is. Never give generic advice such as 'make it more beautiful'. Your fix says exactly "
                 "what must change and what must stay, so the next iteration can be an edit, not a new picture.")  # fmt: skip


def offline_review(call: Any) -> dict[str, Any]:
    """The fake provider's answer (tests): a neutral review that says it never looked."""
    keys = [k.split("=")[0].strip("- ") for k in getattr(call, "prompt", "").splitlines() if k.startswith("- rubric ")]
    return {"seen": "offline: nothing was looked at", "defects": [], "scores": [{"key": k.removeprefix("rubric "), "score": 5} for k in keys],
            "strengths": "", "style_fidelity": "partly", "fix": {"change": "none (offline)", "keep": "everything"}}  # fmt: skip


def weighted(spec: dict[str, Any], scores: dict[str, int]) -> float:
    rubric = spec["review"]["rubric"]
    total = sum(rubric.values()) or 1
    return round(sum(w * min(max(scores.get(k, 0), 0), 10) / 10 for k, w in rubric.items()) * 100 / total, 1)


def review(lib: Any, root: Path, item_id: str, *, settings: Any = None, fresh: bool = False,
           provider: str | None = None) -> dict[str, Any]:  # fmt: skip
    from assetforge.config import load_settings
    from assetforge.llm import plans
    from assetforge.llm.base import TextCall
    from assetforge.llm.structured import generate

    spec, index = load_spec(root), _index(root)
    item = index["items"].get(item_id)
    if not item or not item.get("image"):
        raise NotFoundError(f"No picture for {item_id}")
    style, scene = spec["styles"][item["style"]], spec["scenes"][item["scene"]]
    prompt = (f"Style asked for: {style['name']}. {' '.join(style['direction'].split())}\n"
              + (f"Its drawing recipe (judge style fidelity against this, point by point): {' '.join(style['recipe'].split())}\n"
                 if style.get("recipe") else "")
              + f"It must avoid: {', '.join([*style.get('avoid', []), *spec.get('avoid_everywhere', [])])}.\n\n"
              f"Scene brief: {' '.join(scene['brief'].split())}\n"
              + (f"Who is who: {scene['cast']}\n" if scene.get("cast") else "")
              + (f"The girl must show: {', '.join(spec['hero']['identifiers'])}.\n" if scene.get("hero", True) else "")
              + f"What this scene tests: {', '.join(scene.get('tests', []))}.\n\n"
              f"Review checks (use these names for defects): {', '.join(spec['review']['checks'])}.\n"
              "Score each rubric key 0-10:\n" + "\n".join(f"- rubric {k}" for k in spec["review"]["rubric"]) + "\n")  # fmt: skip
    s = settings or load_settings(lib.paths.home)
    call = TextCall(prompt=prompt, system=REVIEW_SYSTEM, timeout=float(s.get("ASSETFORGE_TEXT_TIMEOUT") or 600),
                    task="book.review.lab", offline=offline_review, images=[root / item["image"]])  # fmt: skip
    resolved = plans.resolve(call.task, s, home=lib.paths.home, override_provider=provider)
    result = generate(lib, call, Review, provider=provider, fresh=fresh, settings=s, project="fablewood-art-lab",
                      resolved=resolved)  # fmt: skip
    data: Review = result.data
    scores = {x.key.strip().lower().removeprefix("rubric ").strip(): x.score for x in data.scores}  # models echo the label
    out = {**data.model_dump(), "scores": scores, "total": weighted(spec, scores), "provider": result.provider, "model": result.model,
           "job_id": result.job_id, "at": time.time()}  # fmt: skip
    item["review"] = out
    _save_index(root, index)
    _log(root, item)
    return out


# ---------------------------------------------------------------------- the owner's verdicts


def set_verdict(root: Path, item_id: str, *, verdict: str | None = None, rating: int | None = None,
                comment: str | None = None, by: str = "owner") -> dict[str, Any]:  # fmt: skip
    """Record a person's judgement. This is the only way anything becomes approved."""
    if item_id not in _index(root)["items"]:
        raise NotFoundError(f"No lab item {item_id}")
    if verdict is not None and verdict not in (*VERDICTS, ""):
        raise InvalidInputError(f"verdict must be one of {VERDICTS}")
    if rating is not None and not 0 <= int(rating) <= 5:
        raise InvalidInputError("rating is 0-5 (0 clears it)")
    data = decisions(root)
    entry = data.get(item_id, {})
    if verdict is not None:
        entry["verdict"] = verdict or None
    if rating is not None:
        entry["rating"] = int(rating) or None
    if comment is not None:
        entry["comment"] = comment
    entry.update({"by": by, "at": time.time()})
    data[item_id] = entry
    (root / "review_gallery").mkdir(exist_ok=True)
    write_atomic(root / "review_gallery" / "decisions.json", json.dumps(data, indent=2) + "\n", backup=False)
    return entry


def _study(root: Path, style_id: str) -> list[str]:
    """Study frames for a style (references/<style>/): shown to people beside the style, never sent to a model."""
    folder = root / "references" / style_id
    return sorted(str(p.relative_to(root)) for p in folder.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")) if folder.is_dir() else []


def state(root: Path) -> dict[str, Any]:
    """Everything the gallery draws: spec summary, every item with its review and verdict."""
    spec, index, verdicts = load_spec(root), _index(root), decisions(root)
    items = sorted(index["items"].values(), key=lambda i: (i["scene"], i["style"], i["iteration"]))
    return {"root": str(root), "version": spec.get("version"),
            "styles": [{"id": k, "name": v["name"], "status": v.get("status"), "test": v.get("test"),
                        "references": v.get("references") or [], "study": _study(root, k)} for k, v in spec["styles"].items()],
            "generation": spec.get("generation") or {},
            "worlds": {k: {"title": v["title"], "essence": " ".join(v["essence"].split()), "characters": list(v["characters"]),
                           "frames": [f["beat"] for f in v["frames"]]} for k, v in (spec.get("worlds") or {}).items()},
            "locks": sorted(p.name for p in (root / "approved_style_locks").glob("*.yaml")) if (root / "approved_style_locks").is_dir() else [],
            "scenes": [{"id": k, "name": v["name"], "brief": " ".join(v["brief"].split())} for k, v in spec["scenes"].items()],
            "rubric": spec["review"]["rubric"], "phases": spec.get("phases", []), "showcase": spec.get("showcase") or {},
            "items": [{**i, "decision": verdicts.get(i["id"])} for i in items],
            "spent_usd": round(sum(i.get("cost_usd") or 0 for i in items), 4)}  # fmt: skip


# ---------------------------------------------------------------------- story worlds (phase 4)
# One four-frame story per style (spec `worlds`). Sheets first: one model sheet per character and one environment
# plate. Frame 1 is painted on top of the environment plate (the first reference image is the one the model edits),
# with the character sheets and the style's approved pictures as further references; frames 2-4 edit frame 1, so the
# place, camera and light carry over. Item ids: W-<style>-<char|env|f1..f4>-i<n>.

MAX_REFS = 16


def _world(spec: dict[str, Any], style_id: str) -> dict[str, Any]:
    world = (spec.get("worlds") or {}).get(style_id)
    if not world:
        raise InvalidInputError(f"spec.yaml has no world for {style_id}")
    return world


def _latest(root: Path, style_id: str, part: str) -> dict[str, Any] | None:
    items = [i for i in _index(root)["items"].values() if i["scene"] == "W" and i["style"] == style_id and i.get("part") == part]
    return max(items, key=lambda i: i["iteration"]) if items else None


def _style_block(spec: dict[str, Any], style_id: str, with_refs: bool) -> str:
    style = spec["styles"][style_id]
    avoid = ", ".join([*style.get("avoid", []), *spec.get("avoid_everywhere", [])])
    recipe = " ".join(style.get("recipe", "").split())
    return (f"Style ({style['name']}): {' '.join(style['direction'].split())}\n"
            + (f"How it is drawn (follow exactly, it overrides any default illustration look): {recipe}\n" if recipe else "")
            + ("Some reference images are approved pictures in this exact style: match their drawing style precisely "
               "(line, colour, shapes, faces, proportions) but not their places or people.\n" if with_refs else "")
            + f"Avoid: {avoid}. No text, letters or numbers anywhere.")  # fmt: skip


def _paint(lib: Any, root: Path, spec: dict[str, Any], style_id: str, part: str, prompt: str, refs: list[str], *,
           folder: str, aspect: str, image_provider: str | None, model: str | None, settings: Any) -> dict[str, Any]:  # fmt: skip
    if book_styles.banned_names(prompt):
        raise InvalidInputError(f"The prompt names {book_styles.banned_names(prompt)}")
    index = _index(root)
    n = 1 + max((i["iteration"] for i in index["items"].values()
                 if i["scene"] == "W" and i["style"] == style_id and i.get("part") == part), default=0)  # fmt: skip
    item_id = f"W-{style_id}-{part}-i{n}"
    gen = spec.get("generation") or {}
    req = AssetRequest(type=AssetType.IMAGE, description=prompt[:400], prompt=prompt, project="fablewood-art-lab",
                       key=f"lab/w/{style_id.lower()}/{part}/i{n}", aspect=aspect, transparent=False,
                       quality=gen.get("quality", "high"), use_profile=False, references=refs[:MAX_REFS],
                       provider=image_provider or gen.get("provider") or "auto", model=model or gen.get("model"),
                       reuse_policy="always_generate", name=f"lab_w_{style_id}_{part}_i{n}",
                       collection="fablewood-art-lab", tags=["art-lab", "world", style_id], purpose="art lab story world")  # fmt: skip
    result = handle(lib, req, settings=settings)
    made = result.generated or {}
    rel = None
    if result.asset_id:
        src = _file(lib, result.asset_id)
        dest = root / folder / style_id
        dest.mkdir(parents=True, exist_ok=True)
        rel = str((dest / f"{part}_i{n}{src.suffix}").relative_to(root))
        shutil.copyfile(src, root / rel)
    item = {"id": item_id, "scene": "W", "style": style_id, "part": part, "iteration": n, "image": rel,
            "asset_id": result.asset_id, "state": result.state, "prompt": prompt, "fix": "",
            "provider": made.get("provider"), "model": made.get("model"), "cost_usd": made.get("cost_usd"),
            "references": refs[:MAX_REFS], "spec_version": spec.get("version"), "created": time.time(), "review": None}  # fmt: skip
    index = _index(root)
    index["items"][item_id] = item
    _save_index(root, index)
    _log(root, item)
    return item


def world_sheets(lib: Any, root: Path, style_id: str, *, only: list[str] | None = None, image_provider: str | None = None,
                 model: str | None = None, settings: Any = None) -> dict[str, Any]:  # fmt: skip
    """One model sheet per character and one environment plate, in the style, matched to its approved pictures."""
    spec = load_spec(root)
    world = _world(spec, style_id)
    refs = style_references(root, spec, style_id)
    block = _style_block(spec, style_id, bool(refs))
    made = []
    for cid, desc in world["characters"].items():
        if only and cid not in only:
            continue
        prompt = (f"{block}\n\nCharacter model sheet for the picture book \"{world['title']}\": {desc}\n"
                  "One page, plain soft cream background: the same character in four full-body views side by side "
                  "(front, three-quarter, side, back), and a row of six small head studies showing happy, sad, curious, "
                  "worried, surprised and determined. Identical design, colours and proportions in every view.")  # fmt: skip
        made.append(_paint(lib, root, spec, style_id, cid, prompt, refs, folder="character_bibles", aspect="3:2",
                           image_provider=image_provider, model=model, settings=settings))  # fmt: skip
    if not only or "env" in only:
        prompt = (f"{block}\n\nEnvironment layout plate for the picture book \"{world['title']}\", with no characters: "
                  f"{world['environment']}\nA wide establishing view from the camera position the story frames will use, "
                  "every important object clearly placed and readable, the light direction obvious. Empty of people and "
                  "animals.")  # fmt: skip
        made.append(_paint(lib, root, spec, style_id, "env", prompt, refs, folder="environment_bibles", aspect="16:9",
                           image_provider=image_provider, model=model, settings=settings))  # fmt: skip
    return {"style": style_id, "items": [{"id": i["id"], "state": i["state"], "cost_usd": i["cost_usd"]} for i in made],
            "cost_usd": round(sum(i.get("cost_usd") or 0 for i in made), 4)}  # fmt: skip


def world_frames(lib: Any, root: Path, style_id: str, *, frames: list[int] | None = None, fix: str = "",
                 image_provider: str | None = None, model: str | None = None, settings: Any = None) -> dict[str, Any]:  # fmt: skip
    """The story's frames. Frame 1 edits the environment plate; each later frame edits the one before. Sheets must exist."""
    spec = load_spec(root)
    world = _world(spec, style_id)
    env = _latest(root, style_id, "env")
    sheets = [_latest(root, style_id, cid) for cid in world["characters"]]
    if not env or not all(sheets):
        raise InvalidInputError(f"Paint {style_id}'s sheets first (`lab world-sheets`)")
    sheet_ids = [s["asset_id"] for s in sheets if s and s.get("asset_id")]
    style_refs = style_references(root, spec, style_id)
    block = _style_block(spec, style_id, bool(style_refs))
    cast = "; ".join(f"{cid}: {desc}" for cid, desc in world["characters"].items())
    made = []
    for k, frame in enumerate(world["frames"], start=1):
        if frames and k not in frames:
            continue
        first = _latest(root, style_id, f"f{k - 1}")  # the previous frame, so story changes (sorted fruit) carry forward
        if k == 1:
            base, how = env["asset_id"], ("The first reference image is the environment plate: keep its place, camera "
                                          "and light exactly, and add the characters and action.")  # fmt: skip
        else:
            if not first:
                raise InvalidInputError(f"Paint frame {k - 1} first: frame {k} is an edit of it")
            base, how = first["asset_id"], (f"The first reference image is frame {k - 1} of this story: keep the same "
                                            "place, camera, light and character designs, keep whatever happened in it, and "
                                            "change only what this beat needs.")  # fmt: skip
        prompt = (f"{block}\n\nFrame {k} of 4 of the picture book \"{world['title']}\" ({' '.join(world['essence'].split())})\n"
                  f"This frame: {frame['beat']}\n{how}\nThe other reference images include each character's model sheet: "
                  f"draw them exactly as designed. Characters: {cast}.\n"
                  f"The thing a child will tap must be clear and separate: {frame.get('tap', '')}."
                  + (f"\nRevision: {fix}" if fix else ""))  # fmt: skip
        refs = [base, *sheet_ids, *[r for r in style_refs if r != base]]
        made.append(_paint(lib, root, spec, style_id, f"f{k}", prompt, refs, folder="continuity_tests", aspect="16:9",
                           image_provider=image_provider, model=model, settings=settings))  # fmt: skip
    return {"style": style_id, "items": [{"id": i["id"], "state": i["state"], "cost_usd": i["cost_usd"]} for i in made],
            "cost_usd": round(sum(i.get("cost_usd") or 0 for i in made), 4)}  # fmt: skip


def lock(root: Path, style_id: str) -> dict[str, Any]:
    """Write a versioned style lock from what the owner approved. Refused unless every frame of the style's world and
    every sheet has the owner's approval."""
    spec = load_spec(root)
    world = _world(spec, style_id)
    verdicts = decisions(root)
    parts = [*world["characters"], "env", *[f"f{k}" for k in range(1, len(world["frames"]) + 1)]]
    latest = {p: _latest(root, style_id, p) for p in parts}
    missing = [p for p, it in latest.items() if not it or (verdicts.get(it["id"]) or {}).get("verdict") != "approve"]
    if missing:
        raise InvalidInputError(f"{style_id} can't be locked yet: not approved by the owner: {', '.join(missing)}")
    folder = root / "approved_style_locks"
    folder.mkdir(exist_ok=True)
    version = 1 + len(list(folder.glob(f"{style_id}.v*.yaml")))
    style = spec["styles"][style_id]
    data = {"id": style_id, "name": style["name"], "version": version, "locked": time.strftime("%Y-%m-%d"),
            "spec_version": spec.get("version"), "direction": " ".join(style["direction"].split()),
            "recipe": " ".join(style.get("recipe", "").split()),
            "exclusions": [*style.get("avoid", []), *spec.get("avoid_everywhere", [])],
            "generation": spec.get("generation") or {},
            "references": {"style": style.get("references") or [], "world": {p: it["id"] for p, it in latest.items()}},
            "approved_examples": [latest[p]["image"] for p in parts],
            "acceptance": ["matches the approved references' line, colour, shapes and faces",
                           "characters match their model sheets", "the place, camera and light hold across frames",
                           "the tap target is clear and separate", "no text, franchise likeness or watermark"],
            "final_test": "pending: one unrelated scene from this lock alone"}  # fmt: skip
    path = folder / f"{style_id}.v{version}.yaml"
    write_atomic(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120), backup=False)
    return {"path": str(path), **data}


def lock_style(root: Path, style_id: str, *, version: int | None = None) -> dict[str, Any] | None:
    """A style lock ready to paint from: its text block, what to avoid, settings and reference asset ids. None when
    the style has no lock. The empty environment plate carries the style with no people; only two pictures with people
    are added, because with more the model redraws those characters instead of the new scene's (FW-02's first lock
    test reused Ada)."""
    folder = root / "approved_style_locks"
    paths = sorted(folder.glob(f"{style_id}.v*.yaml"), key=lambda p: int(p.stem.rsplit(".v", 1)[1]))
    path = folder / f"{style_id}.v{version}.yaml" if version else (paths[-1] if paths else None)
    if not path or not path.is_file():
        return None
    data = yaml.safe_load(path.read_text())
    index = _index(root)["items"]
    world = data["references"]["world"]
    frames = [v for k, v in world.items() if k.startswith("f")]
    picked = [*([world["env"]] if "env" in world else []), *frames[:1], *data["references"]["style"][:1]]
    refs = [index[i]["asset_id"] for i in picked
            if i in index and index[i].get("asset_id")][:MAX_REFS]  # fmt: skip
    text = (f"Style ({data['name']}): {data['direction']}\nHow it is drawn (follow exactly): {data['recipe']}\n"
            "The reference images are approved pictures in this exact style: match their drawing style precisely (line, "
            "colour, shapes, faces, proportions) but not their places, people or story. None of the people or animals in the "
            "reference images may appear: draw only the characters this scene describes, with their own faces, hair and "
            "clothes.")  # fmt: skip
    return {"path": str(path), "data": data, "refs": refs, "text": text, "avoid": ", ".join(data["exclusions"]),
            "generation": data.get("generation") or {}, "version": data.get("version")}


def lock_test(lib: Any, root: Path, style_id: str, scene: str, *, version: int | None = None, image_provider: str | None = None,
              settings: Any = None) -> dict[str, Any]:  # fmt: skip
    """The brief's final test: one unrelated scene from the lock file alone (its recipe, exclusions, settings and
    approved pictures), with nothing from the benchmark or story-world text. Recorded in the lock as pending review."""
    locked = lock_style(root, style_id, version=version)
    if not locked:
        raise InvalidInputError(f"{style_id} has no style lock yet")
    path, data, refs = Path(locked["path"]), locked["data"], locked["refs"]
    prompt = (f"{locked['text']}\n\nScene: {scene}\nA wide landscape frame; keep everything important inside the "
              f"central 4:3 area.\nAvoid: {locked['avoid']}. No text, letters or numbers anywhere.")  # fmt: skip
    if book_styles.banned_names(prompt):
        raise InvalidInputError(f"The prompt names {book_styles.banned_names(prompt)}")
    spec = {**load_spec(root), "generation": data.get("generation") or {}}
    item = _paint(lib, root, spec, style_id, f"locktest-v{data['version']}", prompt, refs, folder="approved_style_locks",
                  aspect="16:9", image_provider=image_provider, model=None, settings=settings)  # fmt: skip
    data["final_test"] = {"scene": scene, "item": item["id"], "image": item["image"], "verdict": "pending owner review"}
    write_atomic(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120), backup=False)
    return {"lock": str(path), "item": item["id"], "image": item["image"], "state": item["state"], "cost_usd": item["cost_usd"]}
