"""Prompts for the picture-book stages. Each stage gets the stages before it as compact JSON, never a summary.

Bump `PROMPT_VERSION` whenever wording changes (it is part of every call's fingerprint through the prompt text).
"""

from __future__ import annotations

import json
from typing import Any

from assetforge.book import styles
from assetforge.book.models import BookConfig, Cast, Concept, PageDraft, Plan

PROMPT_VERSION = 1

AGES = {"4-5": "children aged 4 to 5, read aloud by a grown-up; very short sentences, concrete words, lots of repetition",
        "5-6": "children aged 5 to 6, beginning readers; short sentences, familiar words, some repetition",
        "6-8": "children aged 6 to 8, early independent readers; simple sentences, a few new words in context"}  # fmt: skip

RULES = [
    "Everything is original: invent your own characters, names, places and lines. Never use or imitate characters, "
    "names or text from existing books, shows or brands.",
    "Every interaction belongs to the story: the child does what a character does or makes the next thing happen. "
    "No quizzes, no mini-games, no right/wrong answers, no timers, no scores. A choice only changes how the story "
    "looks, never whether the child succeeds.",
    "Everything can be skipped: the story reads perfectly with no interaction at all.",
    "Gentle and safe: problems are small and concrete, nobody is mocked, grown-ups are kind, the ending is warm. "
    "No fear for its own sake, no peril to the child, no brands, no screens inside the story.",
    "Show feelings through faces, bodies and actions a painter can draw.",
]


def system(config: BookConfig) -> str:
    return "\n".join([
        "You write premium interactive picture books for young children (Fablewood). Your books are read on an iPad "
        "or phone held sideways, one illustrated page at a time.",
        f"Readers: {AGES[config.age]}. Write in {config.language}.",
        *RULES,
        "Return only the requested JSON. Ids are lowercase snake_case starting with a letter.",
    ])


def _j(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(exclude_none=True)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def concept_prompt(config: BookConfig) -> str:
    return (f"Shape the spine of a {config.pages}-page picture book called {config.title!r}.\n"
            f"The idea: {config.idea or config.title}\n"
            "Give a logline a parent would repeat, the heart (what the child feels or learns, never a lecture), a hero "
            "who wants something, a gentle concrete problem, a turn the hero causes by their own action, a warm ending "
            "and one setting a painter can show. Add a refrain only if it is short and fun to say together.")  # fmt: skip


def cast_prompt(config: BookConfig, concept: Concept | dict[str, Any]) -> str:
    style = styles.get(config.style)
    fixed = ("The story's words are fixed (an existing book): the cast must match them exactly, and keep the culture, "
             "place and period the words imply.\n" if config.imported else "")  # fmt: skip
    return (f"{'Story' if config.imported else 'Concept'}: {_j(concept)}\n{fixed}"
            "Create the cast: the hero and at most three others who matter to the plot. Fewer is better. A group (the "
            "villagers, the cows) is one entry.\n"
            "Also the places: every location the story happens in, at most five, each with a `look` that fixes its "
            "layout (landmarks and where they stand), colours, light and weather, so every page there shows the same "
            "place.\n"
            "For each, a `look` that fixes their identity for every page: body shape, size relative to the hero, "
            "colours, clothes, one distinctive feature, so a painter draws the same character every time. "
            f"The book is illustrated as: {style.name.lower()} ({style.best_for}). Looks must be original and must not "
            "resemble any existing character.")  # fmt: skip


def plan_prompt(config: BookConfig, concept: Concept, cast: Cast) -> str:
    one = "at most one interaction on a page" if config.age == "4-5" else "at most two interactions on a page"
    return (f"Concept: {_j(concept)}\nCast: {_j(cast)}\n"
            f"Plan exactly {config.pages} pages, numbered 1 to {config.pages}. Each page has one beat (one thing "
            "happens), a purpose (opening, setup, try, turn, climax, ending, quiet) and the one thing the child should "
            "notice.\n"
            f"Interactions: about half the pages, {one}. Kinds: tap (make something happen), drag (move something; it "
            "always also works by tapping), choice (pick how something looks or which way to go; every option "
            "continues the story). Name each target exactly as the text will (with a count when there are several), "
            "say what the child does in story terms, and the effects (glow, word, sound, rain, darken, flash, grow, "
            "wiggle). Mark the first interaction of each kind `teach`. Leave quiet pages for breathing room, and keep "
            "the last page calm.")  # fmt: skip


def pages_prompt(config: BookConfig, concept: Concept, cast: Cast, plan: Plan) -> str:
    return (f"Concept: {_j(concept)}\nCast: {_j(cast)}\nPlan: {_j(plan)}\n"
            f"Write the words of every page, 1 to {config.pages}, following the plan exactly. At most "
            f"{config.words_per_page} words a page, as 1 to 4 short lines in reading order. Write for reading aloud: "
            "rhythm, sound words, the refrain where it lands. Every interaction target must be named in its page's "
            "text, and its `line` (the word that pops up) must be words from that page. Copy each page's beat and "
            "interaction from the plan; you may tighten the interaction's wording, never add new ones.")  # fmt: skip


def taps_prompt(config: BookConfig, pages: PageDraft) -> str:
    one = "at most one interaction on a page" if config.age == "4-5" else "usually one interaction on a page, never more than two"
    lean = [{"n": p.n, "text": p.text, "picture": p.illustration.action_and_expression if p.illustration else "",
             "things_shown": p.illustration.target_objects if p.illustration else ""} for p in pages.pages]  # fmt: skip
    return (f"Pages (fixed words of an existing book, and what each picture shows): {_j(lean)}\n"
            f"Plan the story taps for this {len(pages.pages)}-page book. The words never change. About half the pages "
            f"get an interaction, {one}; the rest stay quiet, and the last page is calm. Kinds: tap (make something "
            "happen) or drag (move something; it always also works by tapping); no choices, because the story is fixed.\n"
            "Every target must be something the page's picture clearly shows AND its words name, called exactly as the "
            "words do (with a count when there are several). The action is what the child does in story terms, never a "
            "quiz, a score or a test. Effects: glow, word, sound, rain, darken, flash, grow, wiggle. `line` is a word or "
            "two that pop up, taken from that page's own words. Mark the first interaction of each kind `teach`. Favour "
            "moments that make the story funnier or clearer (counting, a surprise, a sound), and vary them across the "
            "book. Return every page, with `interaction` null on quiet pages.")  # fmt: skip


def briefs_prompt(config: BookConfig, concept: Concept | dict[str, Any], cast: Cast, pages: PageDraft) -> str:
    style = styles.get(config.style)
    lean = [{"n": p.n, "text": p.text, "beat": p.beat, "interactions": [i.model_dump(exclude_none=True) for i in p.interactions]}
            for p in pages.pages]  # fmt: skip
    return (f"{'Story' if config.imported else 'Concept'}: {_j(concept)}\nCast: {_j(cast)}\nPages: {_j(lean)}\n"
            f"Write the illustration brief for every page, 1 to {len(pages.pages)}, as the art director of a "
            f"{style.name.lower()} picture book. For each: the story beat, what the child should notice, the character "
            "ids on the page, action and expression (pose, gaze, hands), the setting (place, time, weather, continuity "
            "with the page before), `place` (the id of the cast's place it happens in), the interaction kind, the target objects with their exact count and rough position, "
            "the composition (camera, focal point, foreground, midground, background) and the text-safe zone: a quiet "
            "corner (tl, tr, bl, br) or b (along the bottom) where the words can sit over the picture without hiding "
            "anything that matters. Also give `card`, the same quiet place for a phone.\n"
            f"Device: {styles.DEVICE}. Interaction targets are large, clearly separated and in good contrast. One "
            "dominant action per page, little clutter near targets. The picture contains no words or letters.")  # fmt: skip
