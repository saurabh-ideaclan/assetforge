"""Picture books for young children (Fablewood): the data a book is made of, from the idea to the assembled book.

A picture book is not a visual novel: it is a short run of **pages**, each with a few lines of text, one illustration
and at most a few story-bound interactions. The models follow the Fablewood visual bible (ART_DIRECTION.md v0.1):
every page carries the bible's generation contract as `IllustrationBrief`, art never contains text, and interactions
always belong to the story and can always be skipped. `Page.narration` is the approved narration take
(`book/narration.py`).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from assetforge.llm.plans import ExecutionPlan

Age = Literal["4-5", "5-6", "6-8"]
StyleId = Literal["FW-01", "FW-02", "FW-03", "FW-04", "FW-05"]
InteractionKind = Literal["none", "tap", "drag", "choice"]
Effect = Literal["glow", "word", "sound", "rain", "darken", "flash", "grow", "wiggle"]
Corner = Literal["tl", "tr", "bl", "br", "b"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(Strict):
    """Where an imported book comes from. An original book has no source."""

    title: str
    authors: list[str] = Field(default_factory=list)
    illustrators: list[str] = Field(default_factory=list)
    publisher: str = ""
    url: str = ""
    license: str = Field(description="e.g. CC-BY-4.0; imported books are for internal tests unless the licence allows more")
    attribution: str = Field(description="The credit line the licence requires, shown on the book's last screen")


class BookConfig(Strict):
    title: str = Field(min_length=1)
    slug: str = Field(description="kebab-case; asset keys are pb/<slug>/…")
    idea: str = Field("", description="What the book is about, in the operator's words")
    age: Age = "4-5"
    style: StyleId = Field("FW-01", description="One primary Fablewood style family per book (bible §1)")
    style_version: str = "0.1"
    pages: int = Field(12, ge=4, le=24, description="Story pages, not counting the cover")
    words_per_page: int = Field(40, ge=5, le=120, description="Upper limit per page; early readers need few words")
    language: str = "English"
    source: Source | None = Field(None, description="Set for imported books; None = an original Fablewood book")
    new_art: bool = Field(False, description="An imported book whose words are kept and whose art Fablewood paints anew")
    project: str | None = Field(None, description="AssetForge project owning the assets (default pb-<slug>)")
    provider: str | None = None
    model: str | None = None
    ai: ExecutionPlan | None = None

    @property
    def asset_project(self) -> str:
        return self.project or f"pb-{self.slug}"

    @property
    def imported(self) -> bool:
        return self.source is not None

    @property
    def keeps_art(self) -> bool:
        """An imported book that keeps its own art: nothing to cast, brief or paint."""
        return self.imported and not self.new_art


# ---------------------------------------------------------------------- writing stages


class Concept(Strict):
    """Stage 1, the story's spine. Short on purpose: it is what every later step is held to."""

    title: str
    logline: str = Field(description="One sentence a parent would say about the book")
    heart: str = Field(description="What the child takes away (a feeling or a small truth), never a moral lecture")
    hero: str = Field(description="Who the story follows and what they want")
    problem: str = Field(description="What stands in the way, gentle and concrete")
    turn: str = Field(description="How the hero changes things, by their own action")
    ending: str = Field(description="How it lands: warm, safe, earned")
    setting: str
    refrain: str = Field("", description="An optional repeated line children can join in with")
    tone: str = ""


class Character(Strict):
    id: str = Field(description="lowercase snake_case")
    name: str
    kind: str = Field(description="child, animal, grown-up, creature…")
    role: Literal["hero", "friend", "family", "helper", "other"] = "other"
    personality: str
    look: str = Field(description="Fixed visual identity: shape, colours, clothes, one distinctive feature")
    wants: str = ""


class Place(Strict):
    id: str = Field(description="lowercase snake_case")
    name: str
    look: str = Field(description="Fixed layout so every page there shows the same place: landmarks and where they "
                                  "stand, colours, light, weather")  # fmt: skip


class Cast(Strict):
    characters: list[Character]
    places: list[Place] = Field(default_factory=list, description="Every location the story happens in (at most 5)")


class Target(Strict):
    id: str
    label: str = Field(description="The thing as the text names it, e.g. 'the dark clouds'")
    count: int = Field(1, ge=1, le=6)
    box: list[float] | None = Field(None, description="Where it is in the picture as [x, y, w, h] fractions (centre "
                                                      "x, centre y, width, height); placed after the art exists")  # fmt: skip


class Interaction(Strict):
    kind: InteractionKind = "tap"
    targets: list[Target] = Field(default_factory=list)
    action: str = Field("", description="What the child does, in story terms (gathers the clouds)")
    effect: list[Effect] = Field(default_factory=list)
    line: str = Field("", description="A word or short line that pops up, taken from the page's own text")
    teach: bool = Field(False, description="The first interaction of its kind: a hand shows it once")


class PlannedPage(Strict):
    n: int = Field(ge=1)
    beat: str = Field(description="What happens on this page, in one sentence")
    purpose: Literal["opening", "setup", "try", "turn", "climax", "ending", "quiet"] = "setup"
    child_notices: str = Field(description="The one subject, action or emotion the child should see")
    interaction: Interaction | None = None


class Plan(Strict):
    """Stage 3: the page-by-page plan. Interactions are planned here, so they belong to the story from the start."""

    pages: list[PlannedPage]


class PageTaps(Strict):
    n: int = Field(ge=1)
    interaction: Interaction | None = Field(None, description="None for a quiet page")


class Taps(Strict):
    """The story taps for a book whose words were imported (an original book plans them in its page plan)."""

    pages: list[PageTaps]


class IllustrationBrief(Strict):
    """The bible's §4 generation contract for one page (BOOK_ID and STYLE come from the config)."""

    story_beat: str
    child_should_notice: str
    characters: list[str] = Field(default_factory=list, description="Character ids on the page")
    action_and_expression: str
    setting: str
    place: str = Field("", description="Id of the place (from the cast's places) this page happens in")
    interaction: InteractionKind = "none"
    target_objects: str = Field("", description="Exact count, identities and rough positions")
    composition: str = Field(description="Camera, focal point, foreground / midground / background")
    text_safe_zone: Corner = "tl"
    output: Literal["full scene", "clean background", "transparent sprite", "prop", "expression sheet"] = "full scene"


class Layout(Strict):
    card: Corner = Field("tl", description="Where the text card sits on a wide phone")
    focus: float = Field(0.5, ge=0, le=1, description="Which part of the picture to keep when a 4:3 screen trims it")


class Page(Strict):
    n: int = Field(ge=1)
    text: list[str] = Field(description="The page's lines, in reading order")
    beat: str = ""
    illustration: IllustrationBrief | None = None
    interactions: list[Interaction] = Field(default_factory=list)
    layout: Layout = Field(default_factory=Layout)
    image: str | None = Field(None, description="Imported art: a file relative to the book folder")
    narration: str | None = Field(None, description="The approved narration take, relative to the book folder")


class PageDraft(Strict):
    """What the writer returns for the pages (stage 4)."""

    pages: list[Page]


class Briefs(Strict):
    """What the art director returns (stage 5): one brief per page, by page number."""

    briefs: list[PageBrief]


class PageBrief(Strict):
    n: int
    illustration: IllustrationBrief
    card: Corner = "tl"


Briefs.model_rebuild()


class Issue(Strict):
    level: Literal["error", "warning"]
    where: str
    code: str
    message: str


class Book(Strict):
    """The assembled book: what the reader and the exporters read."""

    title: str
    slug: str
    age: Age
    style: StyleId
    language: str
    source: Source | None = None
    concept: Concept | None = None
    characters: list[Character] = Field(default_factory=list)
    cover: str | None = None
    title_narration: str | None = Field(None, description="The approved take of the title, played on the cover")
    pages: list[Page]
