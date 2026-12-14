"""Checks a picture book against Fablewood's rules without a model call: page count, words per page, interactions
that belong to the story (named in the text, never a quiz), the per-page interaction limit, and no franchise names."""

from __future__ import annotations

import re

from assetforge.book import styles
from assetforge.book.models import BookConfig, Cast, Issue, Page

QUIZ = re.compile(r"\b(correct|wrong answer|right answer|score|points?|quiz|test|timer|hurry up|game over|try again)\b",
                  re.IGNORECASE)  # fmt: skip
STOP = {"the", "a", "an", "of", "some", "his", "her", "their", "its", "and", "little", "big"}


def words(lines: list[str]) -> int:
    return sum(len(line.split()) for line in lines)


def _stems(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z']+", text.lower()) if w not in STOP}


def max_interactions(age: str) -> int:
    return 1 if age == "4-5" else 2  # bible §6: one obvious action at a time for younger readers


def lint(config: BookConfig, pages: list[Page], cast: Cast | None = None) -> list[Issue]:
    out: list[Issue] = []

    def add(level: str, where: str, code: str, message: str) -> None:
        out.append(Issue(level=level, where=where, code=code, message=message))  # type: ignore[arg-type]

    numbers = [p.n for p in pages]
    if numbers != list(range(1, len(pages) + 1)):
        add("error", "book", "page_numbers", f"Pages must be numbered 1..{len(pages)} in order, found {numbers}")
    if not config.imported and len(pages) != config.pages:
        add("warning", "book", "page_count", f"{len(pages)} pages written, {config.pages} planned")
    limit = max_interactions(config.age)
    for page in pages:
        where = f"page {page.n}"
        text = " ".join(page.text)
        if not page.text or not text.strip():
            add("error", where, "empty_page", "The page has no words")
        count = words(page.text)
        if not config.imported and count > config.words_per_page:
            level = "error" if count > config.words_per_page * 1.25 else "warning"
            add(level, where, "too_many_words", f"{count} words (limit {config.words_per_page})")
        live = [i for i in page.interactions if i.kind != "none"]
        if len(live) > limit:
            add("error", where, "too_many_interactions", f"{len(live)} interactions; ages {config.age} get at most {limit}")
        stems = _stems(text)
        for inter in live:
            said = " ".join([inter.action, inter.line, *(t.label for t in inter.targets)])
            if QUIZ.search(said) or QUIZ.search(text):
                add("error", where, "not_story_bound", "Reads like a quiz or game (right/wrong, score, timer); "
                                                       "interactions must belong to the story")  # fmt: skip
            if not inter.targets:
                add("error", where, "no_target", f"A {inter.kind} interaction needs something to touch")
            for target in inter.targets:
                if not (_stems(target.label) & stems):
                    add("warning", where, "target_not_in_text", f"{target.label!r} is not named in the page's words")
            if inter.line and not (_stems(inter.line) & stems):
                add("warning", where, "line_not_in_text", f"The pop-up {inter.line!r} is not from the page's words")
    if pages and any(i.kind != "none" for i in pages[-1].interactions) and len(pages) > 3:
        add("warning", f"page {pages[-1].n}", "busy_ending", "The last page is calmer without an interaction")
    blob = " ".join([" ".join(p.text) + " " + (p.illustration.model_dump_json() if p.illustration else "") for p in pages])
    if cast:
        blob += " " + cast.model_dump_json()
    for name in styles.banned_names(blob):
        add("error", "book", "franchise_name", f"{name!r} must not appear in a Fablewood book or prompt")
    return out
