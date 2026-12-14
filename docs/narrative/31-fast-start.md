# 31. Fast start: the documents an app renders from (contract 2.2)

> 2026-11-19: these documents travel in the FMS package (doc 32); `backend seed` now reads the package by default.

Owner's brief, 2026-11-17: the app's onboarding and home page are slow because it reads everything on the bucket and
parses it before the first frame. Give the first render, the story page, play and progress their own small JSON,
build it in AssetForge, and hand it to the Flutter session.

## 1. What was slow (measured on the published releases and read from the app's code)

- A story appeared on the shelf only after its **whole release was installed**: the manifest, then for every chapter
  the bundle, graph, presentation, asset registry, download plan and strings, **one request after another**.
  *Nobody Rides the Tail* r0002 is 82 documents and 2.03 MB of JSON; *Hold Still* 129 files and 3.5 MB.
- First launch installed the bundled seed (87 files, 4.1 MB) before drawing anything.
- The home list re-read and re-parsed each story's install record once per chapter, on the UI thread (the Flutter
  session's finding; an app-side fix that the documents below make unnecessary).
- The release format itself is sound: it is content-addressed and verifiable. The problem was that nothing smaller
  existed, so the app had no choice but to read all of it.

## 2. Decisions

1. **Derive, do not change.** The new documents are computed from published releases (`story/delivery.py`). No
   release is touched, the signed index keeps its exact shape (the app rejects any index that is not 2.0 with the
   fields it knows), and an app that ignores 2.2 keeps working. Stories already published get the documents with
   one command; no new release ids.
2. **One signed document for the first screen.** `catalog/<channel>/home.json` is an envelope like the index (same
   key and checks). It is the only mutable object added. 6.3 KB for the three stories on staging.
3. **Everything else immutable and named by digest**: `delivery/<story>/<release>/<name>.<sha12>.json`. A better
   generator makes a new key; a published object is never rewritten; a client holding an older home document can
   still fetch what it names (those objects count as referenced while an index lists the release).
4. **A pack embeds the released documents unchanged.** The app's parsers keep working on `pack.graph`,
   `pack.presentation`, `pack.assets`, `pack.downloads`; what changes is one request and one parse per chapter,
   only when the chapter is opened.
5. **Progress is the app's, its numbers are ours.** Each pack says how far through the chapter every node is; each
   story document says where every chapter sits in the whole story. `vn.progress` is the shape the app stores and
   syncs; AssetForge never reads it.
6. **No drift.** Every index change (publish, promote, rollback, unlist, relist) refreshes that channel's fast-start
   documents itself; `backend verify` reports whether the home document is in step; `backend home --yes` repairs.

## 3. The documents

| Kind | Key | When the app reads it | Size (13 chapters) |
|---|---|---|---|
| `vn.home` (signed) | `catalog/<channel>/home.json` | start, onboarding, home | 6.3 KB for three stories |
| `vn.story` | `delivery/<story>/<release>/story.<sha>.json` | a story's page | 17 KB (4.6 KB gzip) |
| `vn.chapter.pack` | `delivery/<story>/<release>/<chapter>.<sha>.json` | a chapter opens | 84-374 KB |
| cover thumbnail | `delivery/<story>/<release>/cover.<sha>.webp` | cards | ~19 KB (480 px long side) |
| `vn.progress` | on the device and the account | every node | under 1 KB |

Field by field, with the update rules for progress, the order of work for the app and the caching rules: the client
kit's `INTEGRATION.md`, section "Fast start: contract 2.2" (`publish/backend.py` `FAST_START`), with the JSON Schemas
and real samples next to it. Models: `story/contract_models.py` (`Home`, `HomeStory`, `StoryDoc`, `StoryChapter`,
`ChapterPack`, `Progress`).

### How the numbers are made

- **Position in a chapter** (`delivery.chapter_progress`): the most words a reader can have read before a node, over
  the longest path through the chapter, as permille. It only grows along any edge, whatever the reader chose; a
  `chapterEnd` or `ending` node is 1000. A loop (none is released) is cut where it closes.
- **Position in the story** (`delivery.story_spans`): a chapter starts after the longest route that reaches it and
  ends at 1000 when it leads nowhere, so the bar never goes backwards and every ending is 100 %.
- **Words and minutes**: the longest route, at 200 words a minute. They are upper bounds ("up to 74 min").
- **Tagline, genres, tags** come from the story's own folder (the world's logline, the direction's genre, subgenres
  and themes): a release does not carry them. When the folder is not on the publishing machine, the last published
  home document's values are kept.
- **Layout**: `featured` is the most recently updated live story and there is one row, "New stories", unless
  `$ASSETFORGE_HOME/backend/home-layout.json` names the hero and rows.

## 4. Commands

- `assetforge backend home [--channel staging|production] [--yes]`: plan, or upload missing objects and replace
  `home.json`. App: `POST /api/backend/home` (`confirm: true` to write).
- `assetforge backend verify`: adds `home` per channel (`present`, `in_step`, `missing`, `ok`).
- `assetforge backend client-kit --out DIR`: schemas for the four kinds, real samples from the newest compiled
  release on the machine, the reference client with `home()`, `story()`, `pack()`, `pack_media()`, `progress()`.
- `assetforge backend seed --out DIR [--channel] [--story ID …]`: what an app bundles for a first launch without
  network, read from the bucket as published: the signed home document, card thumbnails, every story document, and
  the first chapter (pack + first-line media) of the named stories (default: the featured one). Numbered files with
  `keys.json` (bucket key → file) and `seed.json` (sizes); warns over 2.5 MB. One playable story is 0.7 MB.
- A chapter's `thumbnail` in `vn.story` is a 480 px rendition of its opening picture (`thumb.<sha>.webp`, made once
  per picture), not the released full-size file.
- `backend gc` never deletes under `delivery/`.

## 5. What is not done

- The app does not use any of this yet (handed to the Flutter session).
- Nothing was uploaded: the stage bucket's plan is 56 objects, 8.25 MB, for the three published stories.
- Other languages: titles in a home or story document are in the default locale; other locales are reached through
  the release's string tables as before.
- A pack repeats the bytes of the released chapter documents (about 2 MB per 13-chapter story in the bucket). The
  release documents stay the source of truth and the offline install path.
- Contract 2.1 (acting, props, effects, lighting, layered music) is a separate piece of app work; a release that
  uses it says so in `requires`, which the home entry carries so the app can ask for an update instead of failing.
