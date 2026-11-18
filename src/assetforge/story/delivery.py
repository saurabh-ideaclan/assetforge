"""Fast start: the small documents an app renders from (contract 2.2, docs/narrative/31-fast-start.md).

A release is about six documents per chapter. An app that has to read them all before it can show a shelf is slow
(82 documents and 2 MB of JSON for one 13-chapter story, fetched one after another). These documents are DERIVED
from a published release, which is never changed:

- `vn.story`         one per release: what a story's page shows, and where each chapter's pack is;
- `vn.chapter.pack`  one per chapter: the released graph, presentation, assets, downloads and strings in one
                     document, plus how far through the chapter each node is;
- a home entry       what a shelf card shows; `publish/backend.py` collects them into the signed `vn.home`.

Keys carry the digest (`delivery/<story>/<release>/<name>.<sha12>.json`), so a better generator never rewrites a
published object and every object is immutable. Everything here is a pure function of the release's bytes plus the
optional `meta` (tagline, genres, tags: facts the release does not carry).
"""

from __future__ import annotations

import io
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from assetforge.story import contract_models as cm

Get = Callable[[str], bytes]  # key → bytes (KeyError / None-free: raise when missing)
WORDS_PER_MINUTE = 200
THUMB_SIDE = 480  # the longest side of a card thumbnail
PROFILES_FIRST = ("core", "standard", "enhanced")


def release_key(story_id: str, release_id: str) -> str:
    return f"stories/{story_id}/releases/{release_id}/release.json"


def delivery_key(story_id: str, release_id: str, name: str, data: bytes, ext: str = "json") -> str:
    return f"delivery/{story_id}/{release_id}/{name}.{cm.sha256(data)[:12]}.{ext}"


@dataclass
class Built:
    """A release's delivery documents: `objects` is everything to upload (key → bytes), `story` the vn.story
    document with its descriptor, `entry` the facts a home card needs."""

    story_id: str
    release_id: str
    story: dict[str, Any]
    story_desc: dict[str, Any]
    entry: dict[str, Any]
    objects: dict[str, bytes] = field(default_factory=dict)
    packs: dict[str, dict[str, Any]] = field(default_factory=dict)  # chapter id → pack descriptor


def minutes(words: int) -> int:
    return math.ceil(words / WORDS_PER_MINUTE) if words else 0


def _words(text: str | None) -> int:
    return len(text.split()) if text else 0


def _targets(node: dict[str, Any]) -> list[str]:
    out = [node["next"]] if node.get("next") else []
    out += [o["target"] for o in node.get("options", []) if o.get("target")]
    out += [c["target"] for c in node.get("cases", []) if c.get("target")]
    if node.get("fallback"):
        out.append(node["fallback"])
    return out


def chapter_progress(graph: dict[str, Any], strings: dict[str, str]) -> tuple[int, dict[str, int], list[str]]:
    """(words on the longest reading path, node id → permille reached on arriving there, chapters it can lead to).

    The position of a node is the most words a reader can have read before it, over the chapter's longest path: it
    only ever grows as the reader moves on, whatever they chose. A loop (none is released today) is cut where it
    closes."""
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    entry = graph.get("entry")
    if entry not in nodes:
        return 0, {}, []
    weight = {i: _words(strings.get(n.get("textKey", ""))) for i, n in nodes.items()}
    order: list[str] = []  # reverse post-order of the reachable part = a topological order once back edges are cut
    state: dict[str, int] = {}  # 1 on the stack, 2 done
    edges: dict[str, list[str]] = {}
    stack: list[tuple[str, int]] = [(entry, 0)]
    state[entry] = 1
    edges[entry] = [t for t in _targets(nodes[entry]) if t in nodes]
    while stack:
        nid, i = stack[-1]
        if i < len(edges[nid]):
            stack[-1] = (nid, i + 1)
            nxt = edges[nid][i]
            if state.get(nxt) == 1:  # a back edge: cut it
                edges[nid][i] = ""
            elif nxt not in state:
                state[nxt] = 1
                edges[nxt] = [t for t in _targets(nodes[nxt]) if t in nodes]
                stack.append((nxt, 0))
        else:
            state[nid] = 2
            order.append(nid)
            stack.pop()
    order.reverse()
    before = dict.fromkeys(order, 0)  # words read before arriving
    for nid in order:
        after = before[nid] + weight[nid]
        for nxt in edges[nid]:
            if nxt and after > before[nxt]:
                before[nxt] = after
    total = max((before[n] + weight[n] for n in order), default=0)
    reached = {n: (round(1000 * before[n] / total) if total else 0) for n in order}
    for n in order:  # an end of the chapter is the whole chapter, however short the path that got there
        if nodes[n]["type"] in ("chapterEnd", "ending"):
            reached[n] = 1000
    leads = sorted({nodes[n]["nextChapter"] for n in order if nodes[n]["type"] == "chapterEnd" and nodes[n].get("nextChapter")})
    return total, reached, leads


def story_spans(entry: str, words: dict[str, int], leads: dict[str, list[str]]) -> tuple[int, dict[str, tuple[int, int]]]:
    """(words on the longest route, chapter → the permille of the story where it starts and ends). A chapter starts
    after the longest route that reaches it, so progress never goes backwards on any route; an ending is the end."""
    start: dict[str, int] = {entry: 0} if entry in words else {}
    for _ in range(len(words)):  # longest distance; the pass limit also ends a loop between chapters
        moved = False
        for cid in list(start):
            for nxt in leads.get(cid, []):
                if nxt in words and start[cid] + words[cid] > start.get(nxt, -1):
                    start[nxt] = start[cid] + words[cid]
                    moved = True
        if not moved:
            break
    total = max((start[c] + words[c] for c in start), default=0)
    spans: dict[str, tuple[int, int]] = {}
    for cid in words:
        if cid not in start or not total:
            spans[cid] = (0, 0)
            continue
        end = start[cid] + words[cid]
        last = not [n for n in leads.get(cid, []) if n in words]
        spans[cid] = (round(1000 * start[cid] / total), 1000 if last else round(1000 * end / total))
    return total, spans


def thumbnail(data: bytes) -> tuple[bytes, int, int, str] | None:
    """(webp bytes, width, height, average colour) of a card-sized rendition, or None when the picture cannot be read."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            im.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            im.save(out, "WEBP", quality=80, method=6)
            r, g, b = im.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
            return out.getvalue(), im.width, im.height, f"#{r:02x}{g:02x}{b:02x}"
    except Exception:  # noqa: BLE001 - a card without a thumbnail still renders
        return None


def _opening_picture(downloads: dict[str, Any], registry: dict[str, Any]) -> dict[str, Any] | None:
    """The chapter's first background (it is in the `core` set), as it was released: no new file is made."""
    core = (downloads.get("profiles", {}).get("core") or {}).get("assets", [])
    for lid in sorted(core, key=lambda a: (not a.startswith("bg."), not a.startswith("cg."), a)):
        asset = registry.get(lid) or {}
        if asset.get("type") != "image":
            continue
        variants = sorted(asset.get("variants", []), key=lambda v: (v.get("quality", "standard") != "standard", v["file"]["bytes"]))
        if variants and variants[0].get("width") and variants[0].get("height"):
            v = variants[0]
            return {"file": v["file"], "width": v["width"], "height": v["height"]}
    return None


def build(get: Get, story_id: str, release_id: str, *, meta: dict[str, Any] | None = None) -> Built:
    """Derive a release's delivery documents. `get` reads the release's own objects (documents and the cover)."""
    meta = meta or {}
    top_key = release_key(story_id, release_id)
    top_bytes = get(top_key)
    release = json.loads(top_bytes)
    if release.get("kind") != "vn.release" or release.get("storyId") != story_id or release.get("releaseId") != release_id:
        raise cm.ContractError(f"{top_key} is not the manifest of {story_id} {release_id}")
    lang = release["defaultLocale"]
    strings = json.loads(get(release["locales"][lang]["key"])).get("strings", {})
    objects: dict[str, bytes] = {}
    packs: dict[str, dict[str, Any]] = {}
    facts: dict[str, dict[str, Any]] = {}
    smalls: dict[str, dict[str, Any] | None] = {}

    def small_of(picture: dict[str, Any] | None) -> dict[str, Any] | None:
        """A card-sized rendition of a chapter's opening picture (made once per picture; chapters share places).
        When the picture cannot be read, the released one stands in."""
        if picture is None:
            return None
        source = picture["file"]["key"]
        if source not in smalls:
            try:
                made = thumbnail(get(source))
            except (KeyError, OSError):
                made = None
            smalls[source] = None
            if made is not None:
                data, width, height, colour = made
                key = delivery_key(story_id, release_id, "thumb", data, "webp")
                objects[key] = data
                smalls[source] = {"file": cm.descriptor(key, data), "width": width, "height": height, "color": colour}
        return smalls[source] or picture

    for ref in release["chapters"]:
        cid = ref["id"]
        bundle = json.loads(get(ref["manifest"]["key"]))
        docs = {name: json.loads(get(bundle[name]["key"])) for name in ("graph", "presentation", "assets", "downloads")}
        text = json.loads(get(bundle["locales"][lang]["key"])).get("strings", {})
        words, reached, leads = chapter_progress(docs["graph"], text)
        pack = {"kind": "vn.chapter.pack", "schemaVersion": cm.DELIVERY_VERSION, "storyId": story_id, "releaseId": release_id,
                "graphId": release["graphId"], "chapterId": cid, "locale": lang, **docs, "strings": text,
                "locales": {code: d for code, d in bundle["locales"].items() if code != lang},
                "progress": {"words": words, "nodes": reached},
                "sources": {**{n: bundle[n] for n in ("graph", "presentation", "assets", "downloads")},
                            f"locales/{lang}": bundle["locales"][lang]}}  # fmt: skip
        cm.ChapterPack.model_validate(pack)
        data = cm.canonical(pack)
        key = delivery_key(story_id, release_id, cid, data)
        objects[key] = data
        packs[cid] = cm.descriptor(key, data)
        profiles = docs["downloads"].get("profiles", {})
        facts[cid] = {"words": words, "leads": leads, "thumbnail": small_of(_opening_picture(docs["downloads"], docs["assets"].get("assets", {}))),
                      "media": {p: {"bytes": int(v.get("bytes", 0)), "count": len(v.get("assets", []))}
                                for p, v in sorted(profiles.items(), key=lambda kv: (PROFILES_FIRST + (kv[0],)).index(kv[0]))}}  # fmt: skip

    entry = release["entryChapter"]
    total, spans = story_spans(entry, {c: f["words"] for c, f in facts.items()}, {c: f["leads"] for c, f in facts.items()})
    cover = release.get("cover")
    picture = {"file": cover["file"], "width": cover["width"], "height": cover["height"]} if cover and cover.get("width") else None
    small = None
    if picture is not None:
        if cover.get("focalPoint"):
            picture["focalPoint"] = cover["focalPoint"]
        try:
            made = thumbnail(get(cover["file"]["key"]))
        except (KeyError, OSError):
            made = None
        if made is not None:
            data, width, height, colour = made
            key = delivery_key(story_id, release_id, "cover", data, "webp")
            objects[key] = data
            picture["color"] = colour
            small = {"file": cm.descriptor(key, data), "width": width, "height": height, "color": colour}
    title = strings.get(release["titleKey"], story_id)
    summary = strings.get(release.get("summaryKey", ""), "")
    about = {"title": title, "tagline": str(meta.get("tagline") or ""), "summary": summary,
             "genres": list(meta.get("genres") or []), "tags": list(meta.get("tags") or []),
             "cover": picture, "thumbnail": small, "requires": release["requires"]}  # fmt: skip
    story = {"kind": "vn.story", "schemaVersion": cm.DELIVERY_VERSION, "storyId": story_id, "releaseId": release_id,
             "graphId": release["graphId"], "defaultLocale": lang, "locales": release["locales"], **about,
             "entryChapter": entry, "stateSchema": release["stateSchema"],
             "endings": [{"id": e["id"], "kind": e.get("kind") or "", "title": strings.get(e.get("titleKey", ""), ""),
                          "summary": strings.get(e.get("summaryKey", ""), "")} for e in release.get("endings", [])],
             "chapters": [{"id": ref["id"], "number": i, "title": strings.get(ref.get("titleKey", ""), f"Chapter {i}"),
                           "accessPolicyId": ref.get("accessPolicyId", "default"), "words": facts[ref["id"]]["words"],
                           "minutes": minutes(facts[ref["id"]]["words"]), "span": list(spans[ref["id"]]),
                           "next": facts[ref["id"]]["leads"], "pack": packs[ref["id"]], "bundle": ref["manifest"],
                           "thumbnail": facts[ref["id"]]["thumbnail"], "media": facts[ref["id"]]["media"]}
                          for i, ref in enumerate(release["chapters"], start=1)],
             "words": total, "minutes": minutes(total), "migrations": release.get("migrations", []),
             "release": cm.descriptor(top_key, top_bytes)}  # fmt: skip
    cm.StoryDoc.model_validate(story)
    data = cm.canonical(story)
    key = delivery_key(story_id, release_id, "story", data)
    objects[key] = data
    desc = cm.descriptor(key, data)
    first = facts.get(entry, {"media": {}})
    home_entry = {"storyId": story_id, "releaseId": release_id, "graphId": release["graphId"], **about,
                  "chapterCount": len(release["chapters"]), "endingCount": len(release.get("endings", [])),
                  "words": total, "minutes": minutes(total), "defaultLocale": lang, "locales": sorted(release["locales"]),
                  "story": desc, "start": {"chapterId": entry, "pack": packs[entry],
                                           "mediaBytes": first["media"].get("core", {}).get("bytes", 0)}}  # fmt: skip
    return Built(story_id, release_id, story, desc, home_entry, objects, packs)


# ---------------------------------------------------------------------- the home document


def genre_label(slug: str) -> str:
    return " ".join(w.capitalize() for w in slug.replace("_", "-").split("-") if w)


def home_payload(index: dict[str, Any], entries: dict[str, dict[str, Any]], *, at: str,
                 layout: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """The `vn.home` payload for an index: its live stories that have a delivery entry, newest first, with the rows
    and the genres a first screen and an onboarding picker show. `layout` (optional, the owner's) may name the
    `featured` story and replace `rows`; stories it names that are not live are dropped."""
    layout = layout or {}
    stories = []
    for s in index.get("stories", []):
        e = entries.get(s["storyId"])
        if s["status"] != "live" or e is None or e["releaseId"] != s["current"]:
            continue
        stories.append({**e, "addedSequence": s["addedSequence"], "updatedSequence": s["updatedSequence"],
                        "updatedAt": s["updatedAt"], "downloadBytes": s["downloadBytes"]})  # fmt: skip
    stories.sort(key=lambda s: (-s["addedSequence"], s["storyId"]))
    live = [s["storyId"] for s in stories]
    updated = [s["storyId"] for s in sorted(stories, key=lambda s: (-s["updatedSequence"], s["storyId"]))]
    rows = [{"id": str(r["id"]), "title": str(r["title"]), "stories": [i for i in r.get("stories", []) if i in live]}
            for r in layout.get("rows", [])]  # fmt: skip
    rows = [r for r in rows if r["stories"]] or ([{"id": "new", "title": "New stories", "stories": live}] if live else [])
    genres: dict[str, list[str]] = {}
    for s in stories:
        for g in s["genres"]:
            genres.setdefault(g, []).append(s["storyId"])
    featured = layout.get("featured") if layout.get("featured") in live else (updated[0] if updated else None)
    payload = {"kind": "vn.home", "schemaVersion": cm.DELIVERY_VERSION, "channel": index["channel"],
               "catalogSequence": index["catalogSequence"], "generatedAt": at, "featured": featured, "rows": rows,
               "genres": [{"id": g, "label": genre_label(g), "stories": ids} for g, ids in sorted(genres.items())],
               "stories": stories}  # fmt: skip
    cm.Home.model_validate(payload)
    return payload
