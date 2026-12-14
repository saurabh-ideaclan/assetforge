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
    assert all(s["done"] for s in st["stages"]) and st["next"] is None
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
    assert code == 0 and out["next"] is None
    assert (home / "books.json").exists()
    code, out, _ = run_cli(capsys, "--home", str(home), "book", "styles", "--json")
    assert code == 0 and len(out["styles"]) == 5
