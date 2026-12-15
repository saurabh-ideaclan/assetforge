"""Answers for the offline (`fake`) text provider: a small, coherent picture book built from the config, so every
stage, the checks and the reader can be tested without a model."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from assetforge.book.models import BookConfig
from assetforge.llm.base import TextCall

Builder = Callable[[TextCall], Any]

HERO, FRIEND = "pip", "moss"


def concept(config: BookConfig) -> Builder:
    def build(_: TextCall) -> dict[str, Any]:
        return {"title": config.title, "logline": "Pip the hedgehog wants to see the first star, but the clouds keep hiding it.",
                "heart": "Waiting can be full of small wonders.", "hero": "Pip, a small hedgehog who wants to see the first star",
                "problem": "Clouds cover the evening sky.", "turn": "Pip asks Moss the owl to help and they wait together.",
                "ending": "The clouds part and Pip sees the star with a friend beside him.",
                "setting": "A meadow at the edge of a wood, from sunset to night", "refrain": "Where are you, little star?",
                "tone": "gentle and cosy"}  # fmt: skip
    return build


def cast(config: BookConfig) -> Builder:
    def build(_: TextCall) -> dict[str, Any]:
        return {"characters": [
            {"id": HERO, "name": "Pip", "kind": "hedgehog", "role": "hero", "personality": "curious and a little impatient",
             "look": "small round hedgehog, chestnut spines, cream face, bright black eyes, a green scarf", "wants": "to see the first star"},
            {"id": FRIEND, "name": "Moss", "kind": "owl", "role": "friend", "personality": "calm and kind",
             "look": "tall grey-brown owl, twice Pip's height, round amber eyes, one white feather tuft", "wants": "to help Pip"},
        ], "places": [
            {"id": "meadow", "name": "The meadow", "look": "a round meadow at the edge of a wood, one flat stone in the "
             "middle, a big oak on the left, open sky over low hills on the right, evening light from the right"},
        ]}  # fmt: skip
    return build


def _interaction(n: int, total: int) -> dict[str, Any] | None:
    if n % 2 or n == total:  # odd pages and the last page are quiet
        return None
    if n == 2:
        return {"kind": "tap", "targets": [{"id": "clouds", "label": "the clouds", "count": 3}], "action": "Pip blows at the clouds",
                "effect": ["wiggle", "word"], "line": "Puff!", "teach": True}  # fmt: skip
    return {"kind": "tap", "targets": [{"id": "sky", "label": "the sky", "count": 1}], "action": "Pip looks up at the sky",
            "effect": ["glow", "word"], "line": "Little star?", "teach": False}  # fmt: skip


def plan(config: BookConfig) -> Builder:
    def build(_: TextCall) -> dict[str, Any]:
        total = config.pages
        purposes = ["opening"] + ["try"] * (total - 3) + ["climax", "ending"]
        return {"pages": [{"n": n, "beat": f"Pip waits for the star ({n} of {total}).", "purpose": purposes[n - 1],
                           "child_notices": "Pip looking up at the sky", "interaction": _interaction(n, total)}
                          for n in range(1, total + 1)]}  # fmt: skip
    return build


def pages(config: BookConfig) -> Builder:
    def build(_: TextCall) -> dict[str, Any]:
        out = []
        for n in range(1, config.pages + 1):
            inter = _interaction(n, config.pages)
            text = ["Pip looked up at the sky.", "Where are you, little star?"]
            if inter and inter["targets"][0]["id"] == "clouds":
                text = ["Three grey clouds sat on the sky.", "Puff! said Pip. Puff, puff!"]
            if n == config.pages:
                text = ["There you are, little star.", "Pip and Moss smiled."]
            out.append({"n": n, "text": text, "beat": f"Pip waits for the star ({n} of {config.pages}).",
                        "interactions": [inter] if inter else []})
        return {"pages": out}
    return build


def taps(config: BookConfig) -> Builder:
    def build(_: TextCall) -> dict[str, Any]:
        return {"pages": [{"n": 1, "interaction": {"kind": "tap", "targets": [{"id": "line", "label": "One line"}],
                                                   "action": "taps the first line", "effect": ["glow", "word"],
                                                   "line": "One", "teach": True}}]}  # fmt: skip
    return build


def briefs(config: BookConfig) -> Builder:
    def build(_: TextCall) -> dict[str, Any]:
        out = []
        for n in range(1, config.pages + 1):
            inter = _interaction(n, config.pages)
            out.append({"n": n, "card": "tl", "illustration": {
                "story_beat": f"Pip waits for the star ({n} of {config.pages}).", "child_should_notice": "Pip looking up",
                "characters": [HERO, FRIEND] if n > 3 else [HERO], "action_and_expression": "Pip sits on a stone, chin up, eyes wide",
                "setting": "meadow at the edge of a wood, evening", "place": "meadow", "interaction": inter["kind"] if inter else "none",
                "target_objects": f"{inter['targets'][0]['count']} {inter['targets'][0]['label']} in the upper right" if inter else "",
                "composition": "wide shot, Pip lower left third, open sky upper right", "text_safe_zone": "tl"}})  # fmt: skip
        return {"briefs": out}
    return build

