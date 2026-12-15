"""Picture books end to end with the offline text provider: the writing stages, stale stages, the checks, the
Markdown import with its licence, the style families and the CLI contract."""

from __future__ import annotations

from pathlib import Path

import pytest

from assetforge.book import lint as book_lint
from assetforge.book import steps, styles
from assetforge.book.models import BookConfig, Interaction, Page, Source, Target
from assetforge.core.catalog import Library
from assetforge.errors import ConflictError, InvalidInputError
from assetforge.llm import plans
from conftest import run_cli


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASSETFORGE_ENABLE_FAKE_PROVIDER", "1")


def made(lib: Library, root: Path, pages: int = 6) -> steps.Ctx:
    project = steps.init(root, title="Pip and the First Star", idea="A hedgehog waits for a star", pages=pages, provider="fake")
    ctx = steps.Ctx(lib, project)
    result = steps.run(ctx)
    assert result["assembled"] and result["check"]["errors"] == 0, result
    return ctx


def test_every_stage_runs_in_order_and_is_cached(lib: Library, tmp_path: Path, fake: None) -> None:
    ctx = made(lib, tmp_path / "b")
    st = steps.status(ctx.project)
    assert all(s["done"] for s in st["stages"] if s["stage"] not in ("art", "spots")) and st["next"] == "art"
    book = ctx.project.load("assembled")
    assert [p.n for p in book.pages] == list(range(1, 7)) and book.characters[0].id == "pip"
    assert all(p.illustration and p.illustration.composition for p in book.pages)
    assert book.pages[1].interactions[0].targets[0].count == 3  # the plan's interaction reached the page
    again = steps.Ctx(lib, ctx.project)
    assert steps.run(again)["ran"] == [] and again.calls == []  # nothing to do
    steps.concept(again)
    assert again.calls[-1]["reused"] is True  # an identical prompt reuses the stored answer


def test_a_changed_stage_sets_aside_the_stages_after_it(lib: Library, tmp_path: Path, fake: None) -> None:
    ctx = made(lib, tmp_path / "b")
    con = ctx.project.load("concept")
    assert steps._save_stage(ctx, "concept", con) is False  # same content: later stages stay
    assert ctx.project.has("plan")
    assert steps._save_stage(ctx, "concept", con.model_copy(update={"heart": "Friends make waiting easy."})) is True
    assert not ctx.project.has("cast") and not ctx.project.has("pages") and not ctx.project.has("assembled")
    assert (ctx.project.root / "cast.json.back").exists()
    assert steps.status(ctx.project)["next"] == "cast"


def test_init_refuses_to_overwrite_and_checks_the_style(tmp_path: Path) -> None:
    steps.init(tmp_path / "b", title="One")
    with pytest.raises(ConflictError):
        steps.init(tmp_path / "b", title="One")
    with pytest.raises(InvalidInputError):
        steps.init(tmp_path / "c", title="Two", style="FW-09")
    with pytest.raises(InvalidInputError):  # owner: FW-01 only for new books, for now
        steps.init(tmp_path / "e", title="Four", style="FW-02")
    assert steps.init(tmp_path / "d", title="Three", style="fw-01").config.style == "FW-01"
    assert steps.init(tmp_path / "f", title="Five").config.style == "FW-01"


def test_lint_holds_interactions_to_the_story() -> None:
    config = BookConfig(title="T", slug="t", pages=4, words_per_page=10)
    quiz = Interaction(kind="tap", targets=[Target(id="a", label="the apple")], action="Pick the correct answer", line="Yes")
    two = [Interaction(kind="tap", targets=[Target(id="x", label="the moon")]) for _ in range(2)]
    pages = [Page(n=1, text=["Pip saw a pear on the tree today and it was very very round"], interactions=[quiz]),
             Page(n=2, text=["Bluey looked at the moon."], interactions=two)]  # fmt: skip
    codes = {(i.where, i.code) for i in book_lint.lint(config, pages)}
    assert ("page 1", "not_story_bound") in codes and ("page 1", "target_not_in_text") in codes
    assert ("page 1", "line_not_in_text") in codes and ("page 1", "too_many_words") in codes
    assert ("page 2", "too_many_interactions") in codes  # ages 4-5: one action at a time
    assert ("book", "franchise_name") in codes


def test_styles_keep_franchise_names_out() -> None:
    assert set(styles.STYLES) == {"FW-01", "FW-02", "FW-03", "FW-04", "FW-05"}
    assert [s.id for s in styles.STYLES.values() if s.launch] == ["FW-01", "FW-02"]  # the bible's pilot
    assert [s.id for s in styles.STYLES.values() if s.enabled] == ["FW-01"]  # what the owner enabled
    for style in styles.STYLES.values():
        assert styles.banned_names(style.lock) == []  # the lock text itself is clean
    assert styles.banned_names("A dog like Bluey in Hilda's style") == ["bluey", "hilda"]
    assert styles.suits("FW-03", "4-5") == "selected"


def test_book_tasks_get_the_right_model_weight() -> None:
    assert plans.task_kind("book.concept") == "premise" and plans.task_kind("book.plan") == "outline"
    assert plans.task_kind("book.pages") == "scene" and plans.task_kind("book.brief") == "visual"
    assert plans.task_kind("story.scene.s01.p2") == "scene"  # visual-novel tasks unchanged


def test_import_keeps_text_images_and_licence(lib: Library, tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "img").mkdir(parents=True)
    for name in ("c.jpg", "a.jpg"):
        (src / "img" / name).write_bytes(b"\xff\xd8 not really a jpeg")
    (src / "book.md").write_text("# The Red Raincoat\n\n## Cover\n![](img/c.jpg)\n\n## Page 1\n![](img/a.jpg)\n"
                                 "On Sunday, Manu’s parents got him a red raincoat.\n\n## Page 2\nBadaboom!\n")  # fmt: skip
    source = Source(title="The Red Raincoat", license="CC-BY-4.0", attribution="By K. Kasturia, CC BY 4.0")
    project = steps.import_markdown(tmp_path / "b", src / "book.md", source=source, style="FW-03")  # any family
    draft = project.load("pages")
    assert [p.text for p in draft.pages] == [["On Sunday, Manu’s parents got him a red raincoat."], ["Badaboom!"]]
    assert draft.pages[0].image == "images/a.jpg" and (project.root / "images" / "a.jpg").exists()
    assert steps.status(project)["next"] == "assembled"
    book = steps.assemble(steps.Ctx(lib, project))
    assert book.cover == "images/c.jpg" and book.source and book.source.license == "CC-BY-4.0"
    with pytest.raises(InvalidInputError):
        steps.run(steps.Ctx(lib, project))  # an imported book keeps its words
    (src / "bad.md").write_text("no title here\n")
    with pytest.raises(InvalidInputError):
        steps.import_markdown(tmp_path / "c", src / "bad.md", source=source)


def test_cli_contract(capsys: pytest.CaptureFixture[str], home: Path, tmp_path: Path, fake: None) -> None:
    root = str(tmp_path / "b")
    code, out, _ = run_cli(capsys, "--home", str(home), "book", "init", "Pip", "--idea", "A star", "--pages", "4",
                           "--provider", "fake", "--dir", root, "--json")  # fmt: skip
    assert code == 0 and out["status"] == "ok" and out["progress"]["next"] == "concept"
    code, out, _ = run_cli(capsys, "--home", str(home), "book", "make", "--dir", root, "--json")
    assert code == 0 and out["ran"] == ["concept", "cast", "plan", "pages", "briefs"] and out["check"]["errors"] == 0
    code, out, _ = run_cli(capsys, "--home", str(home), "book", "status", "--dir", root, "--json")
    assert code == 0 and out["next"] == "art"
    assert (home / "books.json").exists()
    code, out, _ = run_cli(capsys, "--home", str(home), "book", "styles", "--json")
    assert code == 0 and len(out["styles"]) == 5


def test_art_then_tap_spots(lib: Library, tmp_path: Path, fake: None) -> None:
    from assetforge.book import art

    ctx = made(lib, tmp_path / "b", pages=4)
    out = art.paint(ctx, image_provider="fake")
    assert [r["state"] for r in out["characters"]] and out["painted"] == 4, out
    draft = ctx.project.load("pages")
    assert all(p.image and (ctx.project.root / p.image).is_file() for p in draft.pages)
    assert (ctx.project.root / "images" / "char-pip.png").is_file()
    st = steps.status(ctx.project)
    assert st["next"] == "spots" and not ctx.project.has("assembled")  # new art: re-assemble after
    prompt = art.page_prompt(ctx, draft.pages[0], {c.id: c for c in ctx.project.load("cast").characters})
    assert styles.get("FW-01").lock in prompt and "No text" in prompt and not styles.banned_names(prompt)

    again = art.paint(ctx, image_provider="fake")  # made once: reused by key, nothing new painted
    assert all(r["state"] == "exists" for r in again["pages"]) and again["cost_usd"] == 0
    first = again["pages"][0]["asset_id"]
    redo = art.paint(ctx, pages=[1], redo=True, image_provider="fake")
    assert [r["page"] for r in redo["pages"]] == [1] and lib.get_asset(first).status.value in ("archived", "approved", "candidate")

    placed = art.spots(ctx)
    assert placed["placed"] >= 1
    boxes = [t.box for p in ctx.project.load("pages").pages for i in p.interactions for t in i.targets]
    assert boxes and all(b and len(b) == 4 and all(0 <= v <= 1 for v in b) for b in boxes)
    steps.assemble(ctx)
    assert steps.status(ctx.project)["next"] is None
    # a person moves a box: AI suggestions never overwrite it again unless asked
    draft = ctx.project.load("pages")
    target = next(t for p in draft.pages for i in p.interactions for t in i.targets)
    target.box = [0.1, 0.2, 0.1, 0.1]
    ctx.project.save("pages", draft)
    assert art.spots(ctx)["placed"] == 0
    assert next(t for p in ctx.project.load("pages").pages for i in p.interactions for t in i.targets).box == [0.1, 0.2, 0.1, 0.1]


def test_spot_boxes_are_clamped_inside_the_picture() -> None:
    from assetforge.book.art import _clamp

    assert _clamp([0.99, 0.0, 0.3, 0.2]) == [0.85, 0.1, 0.3, 0.2]
    assert _clamp([0.5, 0.5, 0, 2]) == [0.5, 0.5, 0.08, 1]


def test_imported_words_with_new_art(lib: Library, tmp_path: Path, fake: None) -> None:
    from assetforge.book import art

    src = tmp_path / "text.md"
    src.write_text("# Too Many Things\n\n## Page 1\nOne line.\nTwo lines.\n\n## Page 2\nThe end.\n")
    source = Source(title="Too Many Things", license="CC-BY-4.0", attribution="By someone, CC BY 4.0")
    project = steps.import_markdown(tmp_path / "b", src, source=source, style="FW-01", new_art=True, provider="fake")
    ctx = steps.Ctx(lib, project)
    assert project.config.new_art and not project.config.keeps_art
    assert [s["stage"] for s in steps.status(project)["stages"]] == ["pages", "cast", "briefs", "art", "taps", "spots", "assembled"]
    ran = steps.run(ctx)
    assert ran["ran"] == ["cast", "briefs"]
    draft = project.load("pages")
    assert [p.text for p in draft.pages] == [["One line.", "Two lines."], ["The end."]]  # the words are untouched
    assert all(p.illustration and p.illustration.place == "meadow" for p in draft.pages)
    out = art.paint(ctx, image_provider="fake")
    assert [p["place"] for p in out["places"]] == ["meadow"] and out["painted"] == 2
    assert [r["base"] for r in out["pages"]] == ["place", "page"]  # page 1 edits the plate, page 2 edits page 1
    assert out["pages"][1]["asset_id"] != out["pages"][0]["asset_id"]
    assert (project.root / "images" / "place-meadow.png").is_file()
    assert steps.status(project)["next"] == "taps"
    tapped = steps.taps(ctx)
    assert tapped.pages[0].interactions[0].targets[0].label == "One line" and not tapped.pages[1].interactions
    assert [p.text for p in tapped.pages] == [["One line.", "Two lines."], ["The end."]] and steps.status(project)["next"] == "spots"
    steps.cast(steps.Ctx(lib, project, fresh=True))  # a new cast never sets aside the book's own words
    assert project.has("pages")


def test_cover_is_painted_and_used(lib: Library, tmp_path: Path, fake: None) -> None:
    from assetforge.book import art

    src = tmp_path / "text.md"
    src.write_text("# Too Many Things\n\n## Page 1\nOne line.\n\n## Page 2\nThe end.\n")
    source = Source(title="Too Many Things", license="CC-BY-4.0", attribution="By someone, CC BY 4.0")
    project = steps.import_markdown(tmp_path / "b", src, source=source, style="FW-01", new_art=True, provider="fake")
    ctx = steps.Ctx(lib, project)
    steps.run(ctx)
    out = art.cover(ctx, image_provider="fake")
    assert out["cover"].get("asset_id") and (project.root / "cover.txt").read_text().strip().startswith("images/cover.")
    assert "Too Many Things" in art.cover_prompt(ctx, art._cast(ctx), art.style(ctx))
    assert steps.assemble(ctx).cover == (project.root / "cover.txt").read_text().strip()
