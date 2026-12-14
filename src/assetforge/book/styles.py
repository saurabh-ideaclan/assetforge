"""The Fablewood style families (visual bible v0.1, §3): one primary family per book, its STYLE LOCK used verbatim.

References R01–R08 and the franchise benchmarks (Bluey, Hilda, Lingokids) are for analysis only: they are never
named in a prompt and never sent to an image model (bible §3, AGENT_INSTRUCTIONS 3). `banned_names` catches them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from assetforge.errors import InvalidInputError

VERSION = "0.1"
ENABLED = frozenset({"FW-01"})  # owner, 2026-12-14: the clear narrative cartoon only, for now


@dataclass(frozen=True)
class Style:
    id: str
    name: str
    best_for: str
    lock: str
    risk: str
    ages: dict[str, str]  # age band → primary | selected | simplified
    interaction: str
    references: tuple[str, ...]  # R-ids in the reference pack (analysis only)
    launch: bool  # piloted first (bible §10)

    @property
    def enabled(self) -> bool:
        """Original books may only use an enabled family (owner, 2026-12-14: FW-01 only for now)."""
        return self.id in ENABLED


STYLES: dict[str, Style] = {s.id: s for s in [
    Style("FW-01", "Clear narrative cartoon", "everyday life, humour, emotions and action-heavy stories",
          "Original 2D animated children's adventure illustration, crisp readable contours, rounded but recognizable "
          "anatomy, expressive brows and clear gestures, controlled flat colors, restrained soft shading, layered "
          "domestic or natural environment, balanced warm color palette, clear silhouette separation, clean hand and "
          "object shapes, one dominant story action, polished television-animation production quality, no copied "
          "franchise characters.",
          "generic preschool look or too many saturated competing objects",
          {"4-5": "primary", "5-6": "primary", "6-8": "primary"}, "high", ("R01",), True),
    Style("FW-02", "Textured story cartoon", "friendship, curiosity, gentle adventure and reading",
          "Original modern children's digital gouache illustration, recognizable cartoon human or animal characters, "
          "clean readable outlines where needed, expressive eyes and posture, softly textured opaque paint, warm natural "
          "colors, simplified botanical forms, clear negative space around faces and hands, selective paper grain, soft "
          "diffuse daylight, foreground objects sharply separated from background, polished digital picture-book quality.",
          "texture noise, muddy contours and texture that changes from page to page",
          {"4-5": "primary", "5-6": "primary", "6-8": "primary"}, "high with separated assets", ("R02", "R07", "R03"), True),
    Style("FW-03", "Clear narrative painting", "nature, wonder, reflection and emotional moments",
          "Original softly naturalistic children's digital painting with watercolor or gouache character, recognizable "
          "human and animal anatomy with gentle cartoon proportions, clean focal edges, layered natural environment, "
          "natural warm daylight, controlled soft brush texture, expressive readable face and hands, atmospheric "
          "background with reduced contrast, clear object shapes, restrained detail outside the focal action, no "
          "impressionistic ambiguity, no photorealism, no dramatic obscuring shadows.",
          "low contrast, heavy painted detail, inconsistent lighting when parts move",
          {"4-5": "selected", "5-6": "primary", "6-8": "primary"}, "moderate; close-ups recommended",
          ("R03", "R04", "R05", "R06", "R07", "R08"), False),
    Style("FW-04", "Graphic fantasy adventure", "mysteries, maps, fantasy and exploration",
          "Original graphic 2D fantasy adventure illustration for early elementary children, distinct stylized "
          "silhouettes, expressive readable characters, confident clean contours, controlled atmospheric color palette, "
          "layered landscapes and architectural shapes, visually legible paths and clues, clear "
          "foreground-midground-background separation, gentle mystery rather than horror, polished animated-series "
          "visual storytelling, no copied franchise characters.",
          "overly muted palette, frightening creatures, visual search with no story purpose",
          {"4-5": "simplified", "5-6": "selected", "6-8": "primary"}, "high with clear clues", (), False),
    Style("FW-05", "Playful learning cartoon", "activities, rhymes, counting, matching and sorting",
          "Original modern playful children's learning cartoon, rounded recognizable characters and familiar objects, "
          "clean vector-like shapes, clear expression, large separated manipulable objects, simple layered environment, "
          "cheerful controlled color palette, consistent outline treatment, minimal decorative clutter, immediate visual "
          "hierarchy, warm polished animation-ready design, no copied franchise characters.",
          "feels like a worksheet; keep the interaction inside the plot",
          {"4-5": "primary", "5-6": "primary", "6-8": "selected"}, "high", (), False),
]}

AVOID = ("clutter around targets, ambiguous objects, inconsistent anatomy or clothing, unintended extra objects, clipped "
         "limbs, embedded text, lettering, watermarks, franchise likeness, inaccessible contrast")  # fmt: skip
DEVICE = ("landscape-first; essential content inside the central 4:3 safe area so 4:3, 16:10, 16:9 and wide phones all "
          "work; nothing essential in the bleed")  # fmt: skip

# Named only so they can be kept out of prompts (bible §3: no franchise or artist names in generation prompts).
BANNED = ("bluey", "bingo heeler", "bandit heeler", "chilli heeler", "heeler", "hilda", "lingokids", "lingo kids",
          "ludo studio", "luke pearson", "disney", "pixar", "dreamworks", "studio ghibli", "ghibli", "peppa pig",
          "beatrix potter", "peter rabbit")  # fmt: skip
_BANNED = re.compile(r"\b(" + "|".join(re.escape(b) for b in BANNED) + r")\b", re.IGNORECASE)


def get(style_id: str) -> Style:
    try:
        return STYLES[style_id.upper()]
    except KeyError:
        raise InvalidInputError(f"Unknown style {style_id!r}", hint="Use one of " + ", ".join(STYLES)) from None


def require_enabled(style_id: str) -> Style:
    style = get(style_id)
    if not style.enabled:
        raise InvalidInputError(f"{style.id} ({style.name}) is not enabled yet",
                                hint="New books use " + ", ".join(sorted(ENABLED)) + " for now")
    return style


def banned_names(text: str) -> list[str]:
    """Franchise or artist names found in `text` (lower-cased, unique, in order)."""
    return list(dict.fromkeys(m.group(1).lower() for m in _BANNED.finditer(text or "")))


def suits(style_id: str, age: str) -> str:
    """primary | selected | simplified for this age band (bible §5; design hypotheses, not rules)."""
    return get(style_id).ages.get(age, "selected")
