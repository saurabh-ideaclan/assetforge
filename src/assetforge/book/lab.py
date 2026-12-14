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
            "scenes": [{"id": k, "name": v["name"], "brief": " ".join(v["brief"].split())} for k, v in spec["scenes"].items()],
            "rubric": spec["review"]["rubric"], "phases": spec.get("phases", []), "showcase": spec.get("showcase") or {},
            "items": [{**i, "decision": verdicts.get(i["id"])} for i in items],
            "spent_usd": round(sum(i.get("cost_usd") or 0 for i in items), 4)}  # fmt: skip
