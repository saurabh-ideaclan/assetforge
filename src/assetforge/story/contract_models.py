"""The documents of the visual-novel content contract v2 (see `contract.py`, docs/narrative/26 and, for 2.1, 30).

Every document is `{"kind": "vn.<x>", "schemaVersion": "2.0", …}`. Version 2.1 adds staging to ONE document, the
chapter's `vn.presentation`: character moves and stage effects as cue events, props and lighting in the scene state.
A presentation is written as 2.1 only when it uses any of that, and the release then asks for engine 2.1.0 and the
matching capabilities; everything else (and every story without staging) stays 2.0, byte for byte. The compiler builds plain dicts and validates
them against these models, so what is written is exactly what is checked. Field names follow the contract
(camelCase). File descriptors carry relative object keys only (`check_key` refuses anything else).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

SCHEMA_VERSION = "2.0"
ENGINE_VERSION = "2.0.0"
CAPABILITIES = ["graph.branching@1", "scene.layers@1", "audio.mix@1"]
# 2.1: staging. A release that uses it requires STAGING_ENGINE and the capabilities of what it uses.
STAGING_VERSION = "2.1"
STAGING_ENGINE = "2.1.0"
STAGING_CAPABILITIES = {"acting": "stage.acting@1", "props": "stage.props@1", "effects": "stage.effects@1", "lighting": "stage.lighting@1",
                        "adaptive": "audio.adaptive@1"}
MOVES = ("hop", "jolt", "shake", "tremble", "nod", "bow", "tilt", "lean_in", "recoil", "slump", "rise", "sway", "turn_away",
         "enter_left", "enter_right", "exit_left", "exit_right")  # fmt: skip
EFFECTS = ("shake", "flash", "pulse", "push_in")
LIGHTING = ("dim", "dark", "torch", "red")  # absent = the place as painted
MEDIA_TYPES = {".json": "application/json", ".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg",
               ".ogg": "audio/ogg", ".m4a": "audio/mp4"}  # fmt: skip

# guardrails enforced at compile and validation time
MAX_DOC_BYTES = 4_000_000
MAX_KEY_LENGTH = 512
MAX_NODES = 6000  # per chapter graph
MAX_CONDITION_DEPTH = 6
MAX_AUTO_STEPS = 64  # automatic transitions (condition/action) between two presenting nodes
MAX_TEXT = 8000

_KEY_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
RELEASE_ID = re.compile(r"^r\d{4}$")

NodeId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_][a-z0-9_.]*$", max_length=200)]
TextKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_][a-z0-9_.-]*$", max_length=240)]
StatePath = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$", max_length=120)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ContractError(ValueError):
    """A key or document breaks the contract."""


def check_key(key: str) -> str:
    """A relative object key: ASCII segments joined by '/', no traversal, no absolute path, no query or
    fragment, no percent-encoding, a known media extension. Returns the key or raises ContractError."""
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_LENGTH:
        raise ContractError(f"bad key {key!r}: empty or too long")
    if key.startswith("/") or "\\" in key or "://" in key or ":" in key:
        raise ContractError(f"bad key {key!r}: absolute paths and URLs are not keys")
    if any(ch in key for ch in "?#%&=@~ ") or any(ord(ch) < 33 or ord(ch) > 126 for ch in key):
        raise ContractError(f"bad key {key!r}: queries, fragments, encodings and spaces are not allowed")
    for segment in key.split("/"):
        if segment in ("", ".", "..") or not _KEY_SEGMENT.match(segment):
            raise ContractError(f"bad key {key!r}: segment {segment!r}")
    ext = "." + key.rsplit(".", 1)[-1].lower() if "." in key.rsplit("/", 1)[-1] else ""
    if ext not in MEDIA_TYPES:
        raise ContractError(f"bad key {key!r}: unsupported media type {ext or '(none)'}")
    return key


def media_type(key: str) -> str:
    return MEDIA_TYPES["." + key.rsplit(".", 1)[-1].lower()]


def canonical(doc: Any) -> bytes:
    """The exact bytes of a document: sorted keys, no whitespace, UTF-8."""
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def asset_files(asset: dict[str, Any]) -> list[dict[str, Any]]:
    """Every file an asset entry names: its variants, then (2.1 adaptive music) each layer's files. Anything that
    uploads, checks or plans a release's blobs goes through this, so no kind of file can be left out."""
    files = [v["file"] for v in asset.get("variants", [])]
    for role in sorted(asset.get("stems") or {}):
        files += [v["file"] for v in asset["stems"][role]]
    return files


def descriptor(key: str, data: bytes) -> dict[str, Any]:
    return {"key": check_key(key), "mediaType": media_type(key), "bytes": len(data), "sha256": sha256(data)}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Doc(Strict):
    schemaVersion: Literal["2.0"]


class FileDescriptor(Strict):
    key: str
    mediaType: str
    bytes: int = Field(ge=0)
    sha256: Sha256

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        try:
            return check_key(value)
        except ContractError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("mediaType")
    @classmethod
    def _media(cls, value: str) -> str:
        if value not in MEDIA_TYPES.values():
            raise ValueError(f"unsupported media type {value!r}")
        return value


# ---------------------------------------------------------------------- conditions and effects


class Compare(Strict):
    path: StatePath
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte"]
    value: bool | int


class AllOf(Strict):
    all: list[Condition]


class AnyOf(Strict):
    any: list[Condition]


class NotOf(Strict):
    not_: Condition = Field(alias="not")


Condition = Compare | AllOf | AnyOf | NotOf
AllOf.model_rebuild()
AnyOf.model_rebuild()
NotOf.model_rebuild()


class Effect(Strict):
    op: Literal["set", "add"]
    path: StatePath
    value: bool | int


def condition_depth(cond: dict[str, Any]) -> int:
    if "all" in cond or "any" in cond:
        items = cond.get("all", cond.get("any")) or []
        return 1 + max((condition_depth(c) for c in items), default=0)
    if "not" in cond:
        return 1 + condition_depth(cond["not"])
    return 1


def condition_paths(cond: dict[str, Any]) -> list[dict[str, Any]]:
    """The comparisons inside a condition."""
    if "all" in cond or "any" in cond:
        return [c for item in cond.get("all", cond.get("any")) or [] for c in condition_paths(item)]
    if "not" in cond:
        return condition_paths(cond["not"])
    return [cond]


# ---------------------------------------------------------------------- the chapter graph


class Option(Strict):
    id: Annotated[str, StringConstraints(pattern=r"^o\d+$")]
    textKey: TextKey
    enabledIf: Condition | None = None
    disabledReasonKey: TextKey | None = None
    effects: list[Effect] = Field(default_factory=list)
    target: NodeId


class Case(Strict):
    when: Condition
    target: NodeId


class Narration(Strict):
    id: NodeId
    type: Literal["narration"]
    textKey: TextKey
    presentationRef: str
    next: NodeId


class Dialogue(Strict):
    id: NodeId
    type: Literal["dialogue"]
    speakerId: str
    textKey: TextKey
    presentationRef: str
    next: NodeId


class ChoiceNode(Strict):
    id: NodeId
    type: Literal["choice"]
    textKey: TextKey | None = None
    presentationRef: str
    options: list[Option] = Field(min_length=1)


class ConditionNode(Strict):
    id: NodeId
    type: Literal["condition"]
    cases: list[Case] = Field(min_length=1)
    fallback: NodeId


class Action(Strict):
    id: NodeId
    type: Literal["action"]
    effects: list[Effect]
    next: NodeId


class ChapterEnd(Strict):
    id: NodeId
    type: Literal["chapterEnd"]
    textKey: TextKey | None = None
    presentationRef: str
    nextChapter: str


class EndingNode(Strict):
    id: NodeId
    type: Literal["ending"]
    endingId: str


GraphNode = Annotated[Narration | Dialogue | ChoiceNode | ConditionNode | Action | ChapterEnd | EndingNode,
                      Field(discriminator="type")]  # fmt: skip
PRESENTING = frozenset({"narration", "dialogue", "choice", "chapterEnd"})
AUTOMATIC = frozenset({"condition", "action"})


class Speaker(Strict):
    nameKey: TextKey


class Graph(Doc):
    kind: Literal["vn.chapter"]
    storyId: str
    graphId: str
    chapterId: str
    entry: NodeId
    speakers: dict[str, Speaker] = Field(default_factory=dict)
    nodes: list[GraphNode] = Field(max_length=MAX_NODES)


def node_targets(node: dict[str, Any]) -> list[str]:
    """Every node id a graph node can lead to (within its chapter)."""
    kind = node["type"]
    if kind in ("narration", "dialogue", "action"):
        return [node["next"]]
    if kind == "choice":
        return [o["target"] for o in node["options"]]
    if kind == "condition":
        return [c["target"] for c in node["cases"]] + [node["fallback"]]
    return []


# ---------------------------------------------------------------------- presentation


class Character(Strict):
    characterId: str
    asset: str
    slot: Literal["left", "center", "right"]
    scale: float | None = Field(None, gt=0, le=1)  # 2.1: a full-body performance drawn shorter than a standing figure


class Overlay(Strict):
    asset: str
    kind: Literal["cg"]


class Prop(Strict):
    """2.1: an object the lines name, on screen. `card` = large, centred, for this node only; `held` = small, in a
    corner, for as long as consecutive scene states keep listing it."""

    propId: str
    asset: str
    mode: Literal["card", "held"]


class Loop(Strict):
    asset: str
    gain: float = Field(ge=0, le=1)
    loop: Literal[True] = True
    transitionMs: int = Field(ge=0)
    intensity: int | None = Field(None, ge=0, le=100)  # 2.1, music only: dramatic intensity (layers, not loudness)


class Audio(Strict):
    music: Loop | None
    ambience: Loop | None
    loops: list[Loop] = Field(default_factory=list)


class SceneState(Strict):
    background: str | None
    characters: list[Character]
    overlays: list[Overlay]
    layoutProfile: str
    audio: Audio
    props: list[Prop] | None = None  # 2.1; the key is absent when nothing is shown
    lighting: Literal["dim", "dark", "torch", "red"] | None = None  # 2.1; absent = the place as painted


class CueEvent(Strict):
    id: str
    trigger: Literal["onNodeEnter", "onTextRevealed", "onChoiceCommitted"]
    type: Literal["sound"]
    asset: str
    gain: float = Field(1.0, ge=0, le=1)
    resumePolicy: Literal["suppress"] = "suppress"


class MoveEvent(Strict):
    """2.1: a character performs a move as the node is entered. A character who is in the node's scene state moves
    where they stand; `enter_*` plays instead of the default arrival for someone the previous state did not have;
    `exit_*` names someone the previous state had and this one has not, and plays instead of the default leaving."""

    id: str
    trigger: Literal["onNodeEnter"]
    type: Literal["move"]
    characterId: str
    move: Literal["hop", "jolt", "shake", "tremble", "nod", "bow", "tilt", "lean_in", "recoil", "slump", "rise", "sway",
                  "turn_away", "enter_left", "enter_right", "exit_left", "exit_right"]  # fmt: skip
    resumePolicy: Literal["suppress"] = "suppress"


class EffectEvent(Strict):
    """2.1: a one-shot effect on the stage (never on the text) as the node is entered."""

    id: str
    trigger: Literal["onNodeEnter"]
    type: Literal["effect"]
    effect: Literal["shake", "flash", "pulse", "push_in"]
    resumePolicy: Literal["suppress"] = "suppress"


class Cue(Strict):
    scene: str
    events: list[Annotated[CueEvent | MoveEvent | EffectEvent, Field(discriminator="type")]] = Field(default_factory=list)


class Presentation(Doc):
    schemaVersion: Literal["2.0", "2.1"]  # type: ignore[assignment]
    kind: Literal["vn.presentation"]
    storyId: str
    chapterId: str
    scenes: dict[str, SceneState]
    cues: dict[str, Cue]


def staging_used(presentation: dict[str, Any]) -> set[str]:
    """Which 2.1 features a presentation uses: acting, props, effects, lighting (empty = a 2.0 document)."""
    used: set[str] = set()
    for scene in presentation.get("scenes", {}).values():
        if scene.get("props"):
            used.add("props")
        if scene.get("lighting"):
            used.add("lighting")
        if any(c.get("scale") for c in scene.get("characters", [])):
            used.add("acting")
        if ((scene.get("audio") or {}).get("music") or {}).get("intensity") is not None:
            used.add("adaptive")
    for cue in presentation.get("cues", {}).values():
        for e in cue.get("events", []):
            if e.get("type") == "move":
                used.add("acting")
            elif e.get("type") == "effect":
                used.add("effects")
    return used


# ---------------------------------------------------------------------- assets, locale, downloads


class ImageVariant(Strict):
    id: str
    layout: Literal["landscape", "portrait", "square"] | None = None
    quality: Literal["standard", "high"]
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    focalPoint: list[float] | None = None
    subjectSafeRect: list[float] | None = None
    file: FileDescriptor


class AudioVariant(Strict):
    id: str
    codec: Literal["vorbis", "aac", "opus"]
    container: Literal["ogg", "mp4"]
    quality: Literal["standard", "high"] = "standard"
    durationMs: int = Field(ge=0)
    file: FileDescriptor


class ImageAsset(Strict):
    type: Literal["image"]
    altKey: TextKey
    variants: list[ImageVariant]


class AudioAsset(Strict):
    type: Literal["audio"]
    loop: bool = False
    variants: list[AudioVariant]
    stems: dict[str, list[AudioVariant]] | None = None  # 2.1: the loop's layers by role, the same length as the mix


class AssetRegistry(Doc):
    kind: Literal["vn.assets"]
    storyId: str
    chapterId: str
    assets: dict[str, Annotated[ImageAsset | AudioAsset, Field(discriminator="type")]]


class Locale(Doc):
    kind: Literal["vn.locale"]
    storyId: str
    locale: str
    strings: dict[TextKey, Annotated[str, StringConstraints(max_length=MAX_TEXT)]]


class Profile(Strict):
    documents: list[str]
    assets: list[str]
    qualities: list[Literal["standard", "high"]]
    bytes: int = Field(ge=0)


class Downloads(Doc):
    kind: Literal["vn.downloads"]
    storyId: str
    chapterId: str
    startupNodes: list[NodeId]
    profiles: dict[Literal["core", "standard", "enhanced"], Profile]


class Bundle(Doc):
    kind: Literal["vn.chapter.bundle"]
    storyId: str
    releaseId: str
    chapterId: str
    graph: FileDescriptor
    presentation: FileDescriptor
    assets: FileDescriptor
    locales: dict[str, FileDescriptor]
    downloads: FileDescriptor


# ---------------------------------------------------------------------- release, migration, catalog


class Variable(Strict):
    type: Literal["bool", "int"]
    default: bool | int
    min: int | None = None
    max: int | None = None
    overflow: Literal["clamp", "reject"]


class StateSchema(Strict):
    version: int = Field(ge=1)
    variables: dict[StatePath, Variable]


class Requires(Strict):
    minEngineVersion: str
    capabilities: list[str]


class ChapterRef(Strict):
    id: str
    titleKey: TextKey
    accessPolicyId: str
    manifest: FileDescriptor


class EndingRef(Strict):
    id: str
    kind: str
    titleKey: TextKey
    summaryKey: TextKey


class Cover(Strict):
    asset: str
    altKey: TextKey
    width: int
    height: int
    file: FileDescriptor


class Release(Doc):
    kind: Literal["vn.release"]
    storyId: str
    releaseId: str
    draft: bool | None = None
    graphId: str
    requires: Requires
    defaultLocale: str
    titleKey: TextKey
    summaryKey: TextKey
    entryChapter: str
    stateSchema: StateSchema
    chapters: list[ChapterRef] = Field(min_length=1)
    endings: list[EndingRef] = Field(default_factory=list)
    locales: dict[str, FileDescriptor]
    migrations: list[FileDescriptor] = Field(default_factory=list)
    cover: Cover | None = None


class StateOperation(Strict):
    op: Literal["rename", "default"]
    path: StatePath | None = None
    value: bool | int | None = None
    from_: StatePath | None = Field(None, alias="from")
    to: StatePath | None = None


class Migration(Doc):
    kind: Literal["vn.migration"]
    storyId: str
    fromRelease: str
    toRelease: str
    fromGraphId: str
    toGraphId: str
    nodeAliases: dict[str, str]
    stateOperations: list[StateOperation]


class CatalogRelease(Strict):
    releaseId: str
    graphId: str
    minEngineVersion: str
    publishedAt: str
    manifest: FileDescriptor
    delta: FileDescriptor | None = None  # what changed since the previous release (absent for the first)


class DownloadBytes(Strict):
    core: int = Field(ge=0)
    standard: int = Field(ge=0)


CHANNELS = ("staging", "production")
STORY_STATUSES = ("live", "unlisted")
CHANGE_TYPES = ("story_added", "release_published", "rollback", "story_unlisted", "story_relisted", "promoted")
MAX_CHANGES = 50


class CatalogStory(Strict):
    storyId: str
    status: Literal["live", "unlisted"]
    title: str
    summary: str
    defaultLocale: str
    locales: list[str]
    thumbnail: FileDescriptor | None = None
    current: str
    addedSequence: int = Field(ge=1)
    updatedSequence: int = Field(ge=1)
    updatedAt: str
    chapterCount: int = Field(ge=0)
    downloadBytes: DownloadBytes
    releases: list[CatalogRelease] = Field(min_length=1)


class ChangeSummary(Strict):
    chaptersAdded: int = Field(ge=0)
    chaptersChanged: int = Field(ge=0)
    chaptersRemoved: int = Field(ge=0)
    textOnly: bool
    graphChanged: bool
    downloadBytes: int = Field(ge=0)


class CatalogChange(Strict):
    sequence: int = Field(ge=1)
    at: str
    type: Literal["story_added", "release_published", "rollback", "story_unlisted", "story_relisted", "promoted"]
    storyId: str
    releaseId: str | None = None
    fromReleaseId: str | None = None
    summary: ChangeSummary | None = None


class Catalog(Doc):
    kind: Literal["vn.catalog"]
    channel: Literal["staging", "production"]
    catalogSequence: int = Field(ge=1)
    generatedAt: str
    stories: list[CatalogStory]
    changes: list[CatalogChange] = Field(default_factory=list, max_length=MAX_CHANGES)


# ---------------------------------------------------------------------- delta between two releases


class DeltaChapter(Strict):
    id: str
    documents: list[str]  # graph | presentation | assets | locales/<lang>
    textOnly: bool
    bytes: int = Field(ge=0)


class DeltaChapters(Strict):
    added: list[str]
    removed: list[str]
    unchanged: list[str]
    changed: list[DeltaChapter]


class DeltaBlob(Strict):
    key: str
    bytes: int = Field(ge=0)


class DeltaBlobs(Strict):
    added: list[DeltaBlob]
    dropped: list[str]


class Delta(Doc):
    kind: Literal["vn.delta"]
    storyId: str
    fromRelease: str
    toRelease: str
    fromGraphId: str
    toGraphId: str
    graphChanged: bool
    migration: FileDescriptor | None
    chapters: DeltaChapters
    releaseDocuments: list[str]  # release-level documents whose digest changed (locales/<lang>)
    blobs: DeltaBlobs
    downloadBytes: DownloadBytes


class Envelope(Strict):
    alg: Literal["Ed25519"]
    keyId: str
    payload: str
    signature: str


# ---------------------------------------------------------------------- fast start (2.2): derived delivery documents
#
# A release is ~6 documents per chapter. An app that must read them all before it can show a shelf is slow, so these
# small documents are derived from published releases (never changing them): one signed `vn.home` per channel renders
# the first screen, one `vn.story` renders a story's page, one `vn.chapter.pack` plays a chapter. `vn.progress` is the
# shape of a reader's position, which the app owns. docs/narrative/31-fast-start.md.

DELIVERY_VERSION = "2.2"
Permille = Annotated[int, Field(ge=0, le=1000)]


class Doc22(Strict):
    schemaVersion: Literal["2.2"]


class Picture(Strict):
    file: FileDescriptor
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    color: str | None = Field(None, pattern=r"^#[0-9a-f]{6}$")  # the picture's average colour: a placeholder while it loads
    focalPoint: list[float] | None = None


class StartPack(Strict):
    chapterId: str
    pack: FileDescriptor
    mediaBytes: int = Field(ge=0)  # the chapter's `core` media: what must arrive before its first line shows


class HomeStory(Strict):
    storyId: str
    releaseId: str
    graphId: str
    addedSequence: int = Field(ge=1)
    updatedSequence: int = Field(ge=1)
    updatedAt: str
    title: str
    tagline: str = ""
    summary: str = ""
    genres: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    cover: Picture | None = None
    thumbnail: Picture | None = None  # a small rendition of the cover, for cards
    chapterCount: int = Field(ge=0)
    endingCount: int = Field(ge=0)
    words: int = Field(ge=0)
    minutes: int = Field(ge=0)
    defaultLocale: str
    locales: list[str]
    requires: Requires
    downloadBytes: DownloadBytes
    story: FileDescriptor  # → vn.story
    start: StartPack  # the entry chapter, ready to open


class HomeRow(Strict):
    id: str
    title: str
    stories: list[str]


class HomeGenre(Strict):
    id: str
    label: str
    stories: list[str]


class Home(Doc22):
    kind: Literal["vn.home"]
    channel: Literal["staging", "production"]
    catalogSequence: int = Field(ge=1)  # the index this was built from
    generatedAt: str
    featured: str | None = None
    rows: list[HomeRow]
    genres: list[HomeGenre]
    stories: list[HomeStory]


class MediaSize(Strict):
    bytes: int = Field(ge=0)
    count: int = Field(ge=0)


class StoryChapter(Strict):
    id: str
    number: int = Field(ge=1)
    title: str
    accessPolicyId: str
    words: int = Field(ge=0)  # the longest reading path through the chapter
    minutes: int = Field(ge=0)
    span: tuple[Permille, Permille]  # where the chapter starts and ends in the whole story
    next: list[str]  # chapters it can lead to
    pack: FileDescriptor  # → vn.chapter.pack
    bundle: FileDescriptor  # the release's own chapter manifest
    thumbnail: Picture | None = None  # the chapter's opening picture
    media: dict[str, MediaSize]  # per download profile


class StoryEnding(Strict):
    id: str
    kind: str = ""
    title: str = ""
    summary: str = ""


class StoryDoc(Doc22):
    kind: Literal["vn.story"]
    storyId: str
    releaseId: str
    graphId: str
    defaultLocale: str
    locales: dict[str, FileDescriptor]  # the release's own string tables, for other languages
    title: str
    tagline: str = ""
    summary: str = ""
    genres: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    cover: Picture | None = None
    thumbnail: Picture | None = None
    requires: Requires
    entryChapter: str
    stateSchema: dict[str, Any]
    endings: list[StoryEnding]
    chapters: list[StoryChapter]
    words: int = Field(ge=0)  # the longest route through the story
    minutes: int = Field(ge=0)
    migrations: list[FileDescriptor]
    release: FileDescriptor  # the release manifest this was derived from


class PackProgress(Strict):
    words: int = Field(ge=0)
    nodes: dict[str, Permille]  # node id → how far through the chapter the reader is on reaching it


class ChapterPack(Doc22):
    kind: Literal["vn.chapter.pack"]
    storyId: str
    releaseId: str
    graphId: str
    chapterId: str
    locale: str
    graph: dict[str, Any]  # vn.chapter, exactly as released
    presentation: dict[str, Any]  # vn.presentation
    assets: dict[str, Any]  # vn.assets
    downloads: dict[str, Any]  # vn.downloads
    strings: dict[str, str]  # the chapter's strings in `locale`
    locales: dict[str, FileDescriptor]  # other languages
    progress: PackProgress
    sources: dict[str, FileDescriptor]  # the released documents embedded above


class Progress(Doc22):
    """A reader's position in one story. The app owns it (device and account); the content never reads it."""

    kind: Literal["vn.progress"]
    storyId: str
    releaseId: str
    graphId: str
    chapterId: str
    nodeId: str
    chapterPermille: Permille
    storyPermille: Permille
    state: dict[str, bool | int]
    chaptersRead: list[str] = Field(default_factory=list)
    endings: list[str] = Field(default_factory=list)
    completed: bool = False
    updatedAt: str
