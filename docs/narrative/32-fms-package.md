# 32. FMS is the delivery channel (2026-11-19)

Owner's decision, 2026-11-19: "I want app to follow the standard only." The app's only source is the FMS index for
its build (one URL per build, changed only for the final release build). Stories reach the app when a builder
uploads a package in FMS (Launch → Content → the app → a folder or zip) and presses Publish. AssetForge no longer
writes the app's content to R2.

The end-to-end test on 2026-11-19 proved the format: AssetForge's signed tree → FMS package `vn-catalog` → the app
on the iPhone simulator, with update, rollback, removal and restore all working, and no file rewritten anywhere.

## What AssetForge hands to FMS

One package, `vn-catalog`: the whole signed publish tree, exactly as docs 26, 27 and 31 lay it out.

```
catalog/staging/current.json         signed vn.catalog (catalogSequence)
catalog/staging/home.json            signed vn.home (fast start)
catalog/staging/history/<seq>.json   every index so far
stories/<story>/releases/<rid>/…     release documents + delta-from-<old>.json
blobs/sha256/<digest>.<ext>          media
delivery/<story>/<rid>/…             story pages, chapter packs, thumbnails (contract 2.2)
```

- Keys stay relative to the package root, and the Ed25519 signature holds end to end. FMS never edits a file.
- **Every package is complete**: every object any index in the history reaches, not only what changed. FMS versions
  whole trees and dedupes uploads itself (the E2E sent 56 new files out of 1,844).
- Paths use only `A-Z a-z 0-9 . - _ /`, sit under the four roots, and no root starts with `_`
  (`package.check_key`; an export with any other path is refused).
- The channel inside the package is `staging`. FMS's own versions, rollback and builds take the place of AssetForge's
  production channel.

## How AssetForge keeps it (`publish/package.py`)

- The package lives in `$ASSETFORGE_HOME/backend/package/`, a folder the publisher writes through `LocalClient`: the
  same boto3 calls `r2.Store` makes, so publish, the home refresh, verify and inventory are the code the bucket used.
- Its own `catalog/staging/current.json` is the sequence source. **catalogSequence keeps rising across exports**
  whatever happens to any bucket. An export with nothing new keeps the sequence, and its zip is byte-identical (fixed
  timestamps, sorted entries; media stored, JSON deflated).
- Start once, from the last tree FMS has: `backend package --base DIR|ZIP`. The base must verify with this library's
  key. `--fresh` starts a new package at sequence 1 instead (only for a new app).
- Records: `backend/package-log.jsonl`. The R2 records (`backend/log.jsonl`, `state.json`) are not touched.
  Release receipts in the story folder name the bucket `fms-package`.

## Commands

```bash
assetforge backend package                                       # sequence, each story's current release
assetforge backend package --base .dev/e2e-step4/tree            # once: continue from what FMS has
assetforge backend export they-hanged-me-once [more stories]     # add latest releases, check, write folder + zip
assetforge backend export                                        # the package as it is (no new sequence)
assetforge backend seed --out DIR                                # the app's bundled first launch, read from the package
```

`export` writes `<out>/vn-catalog-<seq>/` and `<out>/vn-catalog-<seq>.zip` (default `<library>/exports/fms/`),
after `verify` (sizes; `--deep` hashes) and an inventory that must be complete. App: the Publishing page's
"FMS package" card (`GET /api/backend/package`, `POST /api/backend/export` with `stories`, plan unless `confirm`).

## R2 is legacy

`backend publish` / `story publish`, `promote`, `rollback`, `unlist`, `relist`, `home --yes`, `repair --yes` and
`gc` write the bucket directly. They are kept, but `r2.Store` refuses every write unless
`ASSETFORGE_R2_LEGACY_WRITES=1` is set for that one command. Reading still works: `status`, `verify`, `ls`, and
`seed --source r2`. The live `vn/catalog/staging/*` keys stay where they were (sequence 4) and are no longer what
the app reads.

## The app team's guide

`backend client-kit` writes INTEGRATION.md for FMS. The app's one setting is the FMS index URL of the build, which
only the release build changes. From that index the app takes `vn-catalog`'s `base + root` as the tree's origin and
follows the FMS reading rules (§6–§8 of `fms-content/if-fms/content_app/CONTRACT.md`). The Flutter app already reads
`assets/config/content.json` `indexUrl` this way. Agents with the FMS MCP can upload an export folder or zip as it is
(`start_content_upload`, then `publish_content` once the person approves the preview).
