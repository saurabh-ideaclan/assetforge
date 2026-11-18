"""Fast start (contract 2.2, doc 31): the signed home document an app renders its first screen from, the story
document, the chapter packs and the reader's progress, all derived from published releases without changing them.
Against the shared in-memory S3 fake: no network, no real SDK."""

from __future__ import annotations

import json
from pathlib import Path

from assetforge.core.catalog import Library
from assetforge.publish import backend
from assetforge.publish.client import Client
from assetforge.story import catalog_sign, contract, delivery
from assetforge.story import contract_models as cm
from assetforge.story.project import StoryProject
from conftest import run_cli
from s3fake import CFG, FakeS3
from test_backend import SID, kite, make_client, publish, rel, text_change  # noqa: F401 (kite is a fixture)


def _get(project: StoryProject):  # noqa: ANN202
    root = project.root / "releases"
    return lambda key: contract.local_path(root, SID, key).read_bytes()


def test_a_release_becomes_a_story_document_and_one_pack_per_chapter(home: Path, kite: StoryProject) -> None:  # noqa: F811
    release = json.loads((rel(kite, "r0001") / "release.json").read_text())
    built = delivery.build(_get(kite), SID, "r0001", meta={"tagline": "A summer of kites.", "genres": ["drama"], "tags": ["family"]})
    story = cm.StoryDoc.model_validate(built.story)
    assert [c.id for c in story.chapters] == [c["id"] for c in release["chapters"]] and story.entryChapter == release["entryChapter"]
    assert story.title and story.tagline == "A summer of kites." and story.genres == ["drama"] and story.words > 0 and story.minutes >= 1
    assert all(k.startswith(f"delivery/{SID}/r0001/") and cm.sha256(v)[:12] in k for k, v in built.objects.items())
    assert built.story_desc["key"] in built.objects and built.story["release"]["sha256"] == cm.sha256((rel(kite, "r0001") / "release.json").read_bytes())

    # a pack is the released documents, unchanged, in one
    for chapter in story.chapters:
        pack = json.loads(built.objects[chapter.pack.key])
        cm.ChapterPack.model_validate(pack)
        bundle = json.loads(_get(kite)(chapter.bundle.key))
        for name in ("graph", "presentation", "assets", "downloads"):
            assert pack[name] == json.loads(_get(kite)(bundle[name]["key"])) and pack["sources"][name] == bundle[name]
        assert pack["strings"] == json.loads(_get(kite)(bundle["locales"]["en"]["key"]))["strings"]
        # progress: the entry is the start, every end of the chapter is all of it, and it never goes down along an edge
        nodes = {n["id"]: n for n in pack["graph"]["nodes"]}
        reached = pack["progress"]["nodes"]
        assert reached[pack["graph"]["entry"]] == 0 and pack["progress"]["words"] == chapter.words
        assert all(reached[i] == 1000 for i, n in nodes.items() if n["type"] in ("chapterEnd", "ending") and i in reached)
        for i, n in nodes.items():
            for target in delivery._targets(n):
                if i in reached and nodes[target]["type"] not in ("chapterEnd", "ending"):
                    assert reached[target] >= reached[i], (i, target)
        assert chapter.media["core"].bytes <= chapter.media["standard"].bytes

    # spans: the entry starts at 0, a chapter never starts before one that leads to it ends, every last chapter ends at 1000
    by_id = {c.id: c for c in story.chapters}
    assert by_id[story.entryChapter].span[0] == 0
    for c in story.chapters:
        assert all(by_id[n].span[0] >= c.span[1] for n in c.next)
        assert c.next or c.span[1] == 1000
    # deterministic: the same release gives the same bytes and keys
    again = delivery.build(_get(kite), SID, "r0001", meta={"tagline": "A summer of kites.", "genres": ["drama"], "tags": ["family"]})
    assert again.objects.keys() == built.objects.keys()


def test_progress_only_grows_and_ends_at_the_ending() -> None:
    graph = {"entry": "a", "nodes": [
        {"id": "a", "type": "narration", "textKey": "a", "next": "c"},
        {"id": "c", "type": "choice", "options": [{"id": "o0", "target": "long"}, {"id": "o1", "target": "z"}]},
        {"id": "long", "type": "narration", "textKey": "long", "next": "z"},
        {"id": "z", "type": "narration", "textKey": "z", "next": "end"},
        {"id": "end", "type": "chapterEnd", "nextChapter": "two"}]}  # fmt: skip
    strings = {"a": "one two three four", "long": "w " * 12, "z": "one two three four"}
    words, reached, leads = delivery.chapter_progress(graph, strings)
    assert words == 20 and leads == ["two"] and reached == {"a": 0, "c": 200, "long": 200, "z": 800, "end": 1000}
    loop = {"entry": "a", "nodes": [{"id": "a", "type": "narration", "textKey": "a", "next": "b"},
                                    {"id": "b", "type": "narration", "textKey": "a", "next": "a"}]}  # fmt: skip
    assert delivery.chapter_progress(loop, strings)[0] == 8  # a loop is cut, not followed
    total, spans = delivery.story_spans("one", {"one": 100, "two": 300, "side": 100, "end": 100},
                                        {"one": ["two", "side"], "two": ["end"], "side": ["end"]})  # fmt: skip
    assert total == 500 and spans == {"one": (0, 200), "two": (200, 800), "side": (200, 400), "end": (800, 1000)}


def test_publishing_writes_the_signed_home_and_a_client_starts_from_it(home: Path, lib: Library, kite: StoryProject, tmp_path: Path) -> None:  # noqa: F811
    s3 = FakeS3()
    receipt = publish(home, kite, "r0001", s3)
    assert receipt["home"]["written"] and receipt["home"]["stories"] == [SID] and not receipt["home"]["problems"]
    assert s3.puts[-1] == "catalog/staging/home.json" and s3.release_puts[-1] == "catalog/staging/current.json"
    assert s3.objects["catalog/staging/home.json"]["cache"] == "no-cache"
    packs = [k for k in s3.objects if k.startswith("delivery/")]
    assert packs and all("immutable" in s3.objects[k]["cache"] for k in packs)
    public = catalog_sign.load_public(home)
    payload = catalog_sign.verify(json.loads(s3.objects["catalog/staging/home.json"]["body"]), public, cm.Home)
    assert payload["catalogSequence"] == 1 and payload["featured"] == SID and payload["rows"][0]["stories"] == [SID]
    assert len(json.dumps(payload)) < 6000  # the whole first screen

    # the reference client: one request for the shelf, one for the story page, one to play
    client = make_client(home, s3, tmp_path / "cache")
    shelf = client.home()
    assert shelf is not None and [s["storyId"] for s in shelf["stories"]] == [SID] and client.home() == shelf
    entry = shelf["stories"][0]
    story = client.story(entry)
    pack = client.pack(story, entry["start"]["chapterId"])
    assert pack["chapterId"] == story["entryChapter"] and client.pack_media(pack, "core")
    assert sum(len(v) for v in client.downloaded.values()) == 2  # the story document and the pack; no release, no bundle
    assert not any("/releases/" in k for keys in client.downloaded.values() for k in keys)

    # the reader's progress, from the documents alone
    state = {k: v["default"] for k, v in story["stateSchema"]["variables"].items()}
    first = Client.progress(story, pack, pack["graph"]["entry"], state, at="t1")
    cm.Progress.model_validate(first)
    assert first["chapterPermille"] == 0 and first["storyPermille"] == 0 and not first["completed"]
    last_node = next(n["id"] for n in pack["graph"]["nodes"] if n["type"] in ("chapterEnd", "ending"))
    done = Client.progress(story, pack, last_node, state, previous=first, at="t2")
    assert done["chapterPermille"] == 1000 and done["chaptersRead"] == [pack["chapterId"]] and done["storyPermille"] >= first["storyPermille"]
    back = Client.progress(story, pack, pack["graph"]["entry"], state, previous=done, at="t3")
    assert back["chapterPermille"] == 1000 and back["storyPermille"] == done["storyPermille"]  # never backwards

    # a tampered home document is refused and the last good one stays
    env = json.loads(s3.objects["catalog/staging/home.json"]["body"])
    env["signature"] = env["signature"][:-4] + "AAA="
    s3.objects["catalog/staging/home.json"]["body"] = json.dumps(env).encode()
    assert client.home() == shelf

    # a new release: the home document follows by itself, the old release's documents stay for apps still holding them
    old = set(packs)
    rid = text_change(lib, kite)
    assert publish(home, kite, rid, s3)["home"]["written"]
    payload = backend.read_home(backend._store(home, s3, CFG), "staging", home)
    assert payload["stories"][0]["releaseId"] == rid and payload["catalogSequence"] == 2
    assert old <= set(s3.objects) and backend.verify(home=home, client=s3, cfg=CFG)["home"]["staging"]["ok"]
    inv = backend.inventory(home=home, client=s3, cfg=CFG)
    assert not inv["orphans"]

    # unlisting takes the story off the first screen at once
    assert backend.set_listed(SID, listed=False, channel="staging", yes=True, home=home, client=s3, cfg=CFG)["home"]["written"]
    assert backend.read_home(backend._store(home, s3, CFG), "staging", home)["stories"] == []


def test_home_is_a_plan_without_yes_and_repairs_itself(home: Path, kite: StoryProject, capsys) -> None:  # noqa: F811, ANN001
    s3 = FakeS3()
    publish(home, kite, "r0001", s3)
    # as if the story had been published before fast start existed
    for key in [k for k in s3.objects if k.startswith("delivery/") or k.endswith("/home.json")]:
        del s3.objects[key]
    assert not backend.verify(home=home, client=s3, cfg=CFG)["home"]["staging"]["ok"]
    s3.puts.clear()
    plan = backend.publish_home(home=home, client=s3, cfg=CFG)
    assert plan["written"] is False and s3.puts == [] and plan["channels"]["staging"]["upload"] and plan["channels"]["staging"]["home_changed"]
    assert "message" in plan["channels"]["production"]  # nothing promoted yet
    done = backend.publish_home(home=home, client=s3, cfg=CFG, yes=True)
    assert done["written"] and s3.puts[-1] == "catalog/staging/home.json" and backend.verify(home=home, client=s3, cfg=CFG)["home"]["staging"]["ok"]
    s3.puts.clear()
    assert backend.publish_home(home=home, client=s3, cfg=CFG, yes=True)["written"] is False and s3.puts == []  # in step: nothing to do

    # the owner's layout names the hero and the rows; unknown stories are dropped
    backend.home_layout_path(home).parent.mkdir(parents=True, exist_ok=True)
    backend.home_layout_path(home).write_text(json.dumps({"featured": SID, "rows": [{"id": "picks", "title": "Our picks", "stories": [SID, "gone"]}]}))
    assert backend.publish_home(home=home, client=s3, cfg=CFG, yes=True)["channels"]["staging"]["home_changed"]
    payload = backend.read_home(backend._store(home, s3, CFG), "staging", home)
    assert payload["rows"] == [{"id": "picks", "title": "Our picks", "stories": [SID]}]


def test_the_client_kit_carries_the_fast_start_schemas_samples_and_guide(home: Path, kite: StoryProject, tmp_path: Path, capsys) -> None:  # noqa: F811, ANN001
    publish(home, kite, "r0001", FakeS3())
    out = tmp_path / "kit"
    code, data, _ = run_cli(capsys, "backend", "client-kit", "--out", str(out), "--json")
    assert code == 0 and data["status"] == "ok"
    for kind in ("vn.home", "vn.story", "vn.chapter.pack", "vn.progress"):
        assert (out / "schemas" / f"{kind}.schema.json").is_file()
    cm.Home.model_validate(json.loads((out / "samples" / "home.sample.json").read_text()))
    cm.StoryDoc.model_validate(json.loads((out / "samples" / "story.sample.json").read_text()))
    cm.ChapterPack.model_validate(json.loads((out / "samples" / "chapter-pack.sample.json").read_text()))
    cm.Progress.model_validate(json.loads((out / "samples" / "progress.sample.json").read_text()))
    guide = (out / "INTEGRATION.md").read_text()
    assert "Fast start: contract 2.2" in guide and "catalog/<channel>/home.json" in guide and "vn.progress" in guide


def test_a_seed_is_the_first_launch_without_a_network(home: Path, kite: StoryProject, tmp_path: Path) -> None:  # noqa: F811
    s3 = FakeS3()
    publish(home, kite, "r0001", s3)
    writes = s3.writes
    result = backend.seed(home=home, out=tmp_path / "seed", client=s3, cfg=CFG)
    assert s3.writes == writes and result["playable"] == [SID] and not result["missing"] and not result["warnings"]
    keys = json.loads((tmp_path / "seed" / "keys.json").read_text())
    read = lambda key: (tmp_path / "seed" / keys[key]).read_bytes()  # noqa: E731
    payload = catalog_sign.verify(json.loads(read("catalog/staging/home.json")), catalog_sign.load_public(home), cm.Home)
    entry = payload["stories"][0]
    story = json.loads(read(entry["story"]["key"]))
    pack = json.loads(read(entry["start"]["pack"]["key"]))
    assert cm.sha256(read(entry["story"]["key"])) == entry["story"]["sha256"] and pack["chapterId"] == story["entryChapter"]
    if entry.get("thumbnail"):
        assert entry["thumbnail"]["file"]["key"] in keys
    # the first chapter's first-line media is there, each once; chapter cards are small pictures of their own
    media = [k for k in keys if k.startswith("blobs/")]
    assert media and len(set(keys.values())) == len(keys) and sum(result["by_group"].values()) == result["bytes"]
    small = [c["thumbnail"] for c in story["chapters"] if c.get("thumbnail")]
    assert all(t["file"]["key"].startswith(f"delivery/{SID}/r0001/thumb.") and max(t["width"], t["height"]) <= 480 for t in small)
    # a second run replaces the folder; an unknown story is refused before anything is written
    assert backend.seed(home=home, out=tmp_path / "seed", client=s3, cfg=CFG)["objects"] == result["objects"]
    try:
        backend.seed(home=home, out=tmp_path / "seed", stories=["nope"], client=s3, cfg=CFG)
        raise AssertionError("an unknown story was accepted")
    except backend.InvalidInputError:
        pass


def test_music_layers_are_files_of_the_release_like_any_other(tmp_path: Path) -> None:
    from assetforge.story import delta as deltas

    f = lambda name, n: {"key": f"blobs/sha256/{name}", "mediaType": "audio/ogg", "bytes": n, "sha256": "0" * 64}  # noqa: E731
    v = lambda name, n, c: {"id": c, "codec": "aac" if c == "mp4" else "vorbis", "container": c, "quality": "standard",  # noqa: E731
                            "durationMs": 1, "file": f(name, n)}  # fmt: skip
    asset = {"type": "audio", "loop": True, "variants": [v("mix.ogg", 9, "ogg"), v("mix.m4a", 8, "mp4")],
             "stems": {"bass": [v("bass.ogg", 3, "ogg"), v("bass.m4a", 2, "mp4")], "melody": [v("mel.ogg", 4, "ogg")]}}  # fmt: skip
    # upload, validation and verify all list a release's files through this: the layers are in it
    assert [x["key"].rsplit("/", 1)[1] for x in cm.asset_files(asset)] == ["mix.ogg", "mix.m4a", "bass.ogg", "bass.m4a", "mel.ogg"]
    # an app downloading the asset gets the mix and one file per layer, in its preferred container
    client = Client.__new__(Client)
    client.audio = ["mp4", "ogg"]
    assert [x["key"].rsplit("/", 1)[1] for x in client._pick(asset, ["standard"])] == ["mix.m4a", "bass.m4a", "mel.ogg"]
    # a profile's size plan counts the layers too
    tree = deltas.Tree.__new__(deltas.Tree)
    tree.release, tree.registries = {}, {"c": {"assets": {"music.x": asset}}}
    tree.downloads = {"c": {"profiles": {"standard": {"assets": ["music.x"], "qualities": ["standard"]}}}}
    assert sorted(k.rsplit("/", 1)[1] for k in deltas.profile_blobs(tree, "standard")) == ["bass.ogg", "mel.ogg", "mix.ogg"]
