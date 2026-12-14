"""A picture book lives in a plain folder (default ./book/<slug>/), like a story:

    book.json       config (title, age, style family, pages, source for imported books)
    concept.json    stage 1: the story's spine
    cast.json       stage 2: characters with fixed looks
    plan.json       stage 3: page-by-page beats and the interactions that belong to them
    pages.json      stage 4: the words of every page (stage 5 adds each page's illustration brief)
    assembled.json  the finished book the reader and exporters read
    lint.json       the last check
    images/         imported art (an imported book only)

Writes are atomic and keep the previous version as `<name>.back` (story/project.py's `write_atomic`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from assetforge.book.models import Book, BookConfig, Cast, Concept, PageDraft, Plan
from assetforge.errors import InvalidInputError, NotFoundError
from assetforge.story.project import write_atomic

M = TypeVar("M", bound=BaseModel)
FILES: dict[str, tuple[str, type[BaseModel], str]] = {  # part → (file, model, the step that makes it)
    "config": ("book.json", BookConfig, "init"),
    "concept": ("concept.json", Concept, "concept"),
    "cast": ("cast.json", Cast, "cast"),
    "plan": ("plan.json", Plan, "plan"),
    "pages": ("pages.json", PageDraft, "write"),
    "assembled": ("assembled.json", Book, "assemble"),
}


class BookProject:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()

    def path(self, part: str) -> Path:
        return self.root / FILES[part][0]

    def has(self, part: str) -> bool:
        return self.path(part).exists()

    def load(self, part: str) -> BaseModel:
        name, cls, step = FILES[part]
        path = self.root / name
        if not path.exists():
            raise NotFoundError(f"{name} not found in {self.root}", hint=f"Run `assetforge book {step}` first")
        try:
            return cls.model_validate_json(path.read_text())
        except ValueError as exc:
            raise InvalidInputError(f"{path} is not a valid {cls.__name__}: {exc}") from exc

    def save(self, part: str, value: BaseModel) -> Path:
        path = self.path(part)
        write_atomic(path, value.model_dump_json(indent=2, exclude_none=True) + "\n")
        return path

    def drop(self, *parts: str) -> None:
        """Remove later stages that an earlier change made stale (their `.back` copy stays)."""
        for part in parts:
            path = self.path(part)
            if path.exists():
                write_atomic(path.with_name(path.name + ".back"), path.read_text(), backup=False)
                path.unlink()

    @property
    def config(self) -> BookConfig:
        return self.load("config")  # type: ignore[return-value]


# ---------------------------------------------------------------------- registry (the app lists every book)


def _registry(home: Path) -> Path:
    return Path(home) / "books.json"


def registered(home: Path) -> dict[str, Path]:
    try:
        data = json.loads(_registry(home).read_text())
    except (OSError, ValueError):
        return {}
    return {bid: Path(p) for bid, p in data.get("books", {}).items() if (Path(p) / "book.json").exists()}


def register(home: Path, project: BookProject) -> str:
    """Remember a book folder; returns its stable id (the slug, suffixed if another folder has it)."""
    try:
        data = json.loads(_registry(home).read_text())
    except (OSError, ValueError):
        data = {}
    books: dict[str, str] = data.get("books", {})
    for bid, path in books.items():
        if Path(path) == project.root:
            return bid
    base = project.config.slug
    bid, n = base, 2
    while bid in books and (Path(books[bid]) / "book.json").exists():
        bid, n = f"{base}-{n}", n + 1
    books[bid] = str(project.root)
    write_atomic(_registry(home), json.dumps({"books": books}, indent=2) + "\n", backup=False)
    return bid
