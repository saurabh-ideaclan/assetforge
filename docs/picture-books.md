# Picture books (Fablewood)

Owner's brief (2026-12-14): Asset Forge makes Fablewood picture books for ages 4–8 end to end, reusing what it
already does for visual novels, and follows the Fablewood visual bible (`ART_DIRECTION.md` v0.1, kept with the
Fablewood repo's reference pack). Plan and phases: Fablewood `docs/ASSETFORGE_STORYBOOK_PLAN.md`.

A picture book is not a visual novel. It is a short run of **pages**, each with a few lines of text, one illustration
and at most one or two story-bound interactions, so it is a sibling format (`src/assetforge/book/`) and leaves
`story/` untouched.

## Phase 1 (built): writing, import, checks

| Stage | Command | File | What it holds |
|---|---|---|---|
| init | `book init TITLE --idea … --age 4-5 --pages 12` (style FW-01) | book.json | config; one style family per book |
| 1 concept | `book concept` | concept.json | logline, heart, hero, problem, turn, ending, setting, refrain |
| 2 cast | `book cast` | cast.json | characters with a fixed `look` |
| 3 plan | `book plan` | plan.json | page beats, purpose, what the child notices, the planned interaction |
| 4 words | `book write` | pages.json | each page's lines, held to the plan |
| 5 briefs | `book brief` | pages.json | each page's `illustration` (the bible's generation contract) + text-card corner |
| assemble | `book assemble` | assembled.json | the finished book |
| check | `book check` | lint.json | the Fablewood rules, no model call |

`book make` runs every stage not done yet, then assembles and checks. `book status` shows what's done and next.
`book show` prints the book. Model calls go through `llm.structured.generate` like the story steps: they're cached
by fingerprint, so re-running is free unless you pass `--fresh`. Task kinds `book.concept|plan|pages|brief` map to
`premise|outline|scene|visual` in `llm/plans.task_kind`, so managed plans use Opus for the heavy stages on Claude.

**A stage that changes sets aside the stages after it** (`steps._save_stage` → `BookProject.drop`, keeping a `.back`
copy). Nothing is painted or read from an older version of the story.

**Import:** `book import FILE.md --license … --attribution …` reads `# Title`, `## Cover` and `## Page N` sections
with optional `![](image)` lines. The text is kept exactly, images are copied into `images/`, and the licence and
credit are stored in `Source`. An imported book needs no writing stages: `pages → assembled`.

**Style families:** `book/styles.py` (`book styles`) holds FW-01…FW-05, with each STYLE LOCK verbatim from the bible,
the age matrix and the reference IDs (analysis only). The bible pilots FW-01 and FW-02; **the owner enabled FW-01 only for now (2026-12-14)**: new books must use an enabled family (`styles.ENABLED`), imports may record any. `banned_names` keeps
franchise and artist names (Bluey, Hilda, Lingokids…) out of books and prompts. `check` reports them as errors.

**Checks** (`book/lint.py`):
- **Errors:**
  - pages out of order;
  - an empty page;
  - more than 125% of the word limit;
  - too many interactions per page (1 for ages 4–5, 2 above);
  - quiz or score wording;
  - an interaction with nothing to touch;
  - franchise names.
- **Warnings:**
  - over the word limit;
  - a target not named in the page's words;
  - a pop-up line not taken from the page;
  - an interaction on the last page;
  - page count different from the plan.

Books are registered in `$ASSETFORGE_HOME/books.json` (the app will list them). Tests: `tests/test_book.py`
(offline provider).

## The app: watching and correcting (built)

Owner's brief (2026-12-14): people need to monitor every stage, correct it and step in. **Picture books** in the sidebar
(`#/book`, `static/views/book.js` + `book.css`, API `app/api_book.py`):
- **Hub:** every book with its cover, style, stage progress, next step and check result, plus "New picture book"
  (title, idea, ages, pages, word limit; the style is FW-01).
- **Book page:**
  - A stage stepper, with **Run next** and **Run every remaining stage**. Each run is a durable task (`book.<stage>`,
    one at a time per book through the shared `text` lock) and shows in Activity.
  - A live banner while a stage runs, with **Try again** when one stops.
  - The check with every issue.
  - One editable section per stage: concept fields; cast with name, kind, role, look and personality; the page plan
    with beat, purpose, what the child notices and the interaction's action and pop-up word; the pages with words,
    interactions and the illustration brief (text corner included).
  - **Redo** asks the writer again, and **Save changes** stores a person's edit. Both confirm first when later stages
    would be set aside.
  - An Activity list of every run on the book, with the provider and model behind each call.
- **Live:** the feed topic `books` (registry + each book folder's JSON files) redraws the page while keeping anything
  typed.
- **Monitoring:** `/book-media/{id}/…` serves only the book's own `images/`. A check is shown only while the pages it
  checked exist.
- Tests: `tests/test_book_app.py`.

## Art, tap spots and the child's reader (built)

Owner's brief (2026-12-14): see the real look and feel, not only a storyboard.
- **Art** (`book/art.py`, `book paint`, app stage "Art"):
  - one character sheet per cast member (`book/<slug>/char/<id>`), then one painting per page (`book/<slug>/page/<n>`);
  - prompts are the brief, the style's STYLE LOCK verbatim and the sheets of the characters on the page as references;
  - paid image calls go through `request.handle` (budget, cost, review); a painting is reused by key unless redone,
    and a redo archives the old one. Files are copied to `<book>/images/pNN.png`.
- **Tap spots** (`book spots`, app stage "Tap spots"): a vision model places each interaction target as a box
  `[cx, cy, w, h]`. It never moves a box a person placed unless `--redo`.
- **Reader** (`static/reader.html?book=<id>`, the book page's **Read it**): the approved Fablewood prototype, generalised.
  - It shows in an iPad, iPhone, upright iPhone or full-window frame.
  - Effects: glow, word, sound, rain, darken, flash, grow and wiggle; a target with `count` counts its taps.
  - `&edit=1` (**Place tap spots**) is the editor: drag a box, drag its corner to resize, **Suggest with AI**, **Save**.
  - Saving page edits re-assembles at once (no model call).
- Status order for originals: concept, cast, plan, pages, briefs, art, spots, assembled. "Run every writing stage"
  never paints; Art asks first because it costs money.

## Narration (built, 2026-12-16)

Owner's ask: Gemini TTS in batches, expression only where needed, a locked voice cast picked per book, durable batches,
usage tracking, and an easy screen. Plan and verified API facts: Fablewood `docs/NARRATION_TTS_PLAN.md`.

- **Script** (`book/narration.py`, `narration.json` in the book folder): one line per printed line, the same words,
  a `style` (delivery) and at most 2 vocal tags a page from the allowlist (`tts/voices.py`: free / care / never).
  The check strips tags and requires the exact printed words. `book narrate` asks the signed-in model for the script
  and a voice from the **locked cast** (`tts cast --file voice_locks.yaml`, pointer in `<home>/voice_cast.json`);
  pages a person edited survive a redraft. `tts voice X` changes the book's voice; approved takes stay.
- **Takes and the ledger** (`tts/batches.py`, schema v9 `tts_batches` + `tts_items`, `usage_records.output_audio_tokens/audio_ms`):
  one request per page, keyed by its fingerprint (model + voice + request), written to `audio/<voice>/pNN-<key8>.wav`.
  `tts submit` (needs `--yes`) writes the batch ahead, reserves the budget on a `generation_jobs` row of kind `tts`
  (a paid kind; `queue.recover` leaves it alone), then calls the provider. `tts sync` adopts a batch created just
  before a crash (never resubmits blindly), downloads results to `jobs/<job>/output.jsonl` before reading them,
  ingests idempotently, checks each take (length vs words, silence) and requeues missing/failed pages up to 3 times.
  `tts audit` proves nothing is lost. `--now` uses the standard call (2× price) through the same ingest.
- **Prices** (`core/pricing.py`): `output_audio` rate; Batch = half; dated change on 2027-01-01 (`DATED`).
- **Approval:** `tts approve --page N` (or the app) makes a loudness-matched M4A delivery copy (-18 LUFS) and
  `assemble` puts it in `Page.narration`.
- **App:** a Narration card on the book page (`views/book.js` `narrationCard`): voice picker (locked cast), why,
  Make narration with the estimate and a confirm, per-page player, Approve / Make now, script editor with a tag menu,
  batches. API: `/api/books/{id}/narration[/save|voice|approve|sync]`; stages `narrate` and `speak` run as book tasks;
  `watch_narration` (a `tts.watch` task) polls open batches and is restarted when the app starts.
- Tests: `tests/test_tts.py` (offline `FakeTTS`; `tts.provider.OVERRIDE`). Dry runs: `ASSETFORGE_TTS_PROVIDER=fake`.
- **Not built yet:** word timings (forced alignment) and highlighting in the reader; the in-app voice audition grid
  (`tts audition` exists on the CLI); two-voice pages.

## Art lab (built, phase 1)

Owner's brief (2026-12-14): test, compare and lock the five style directions before more book art. Code:
`book/lab.py`, the `assetforge lab init|run|review|verdict|status` commands, the API in `app/api_book.py`
(`/api/lab*`, `/lab-media/…`), and the app view **Art lab** (`#/artlab`, `views/artlab.js` + `artlab.css`).

- **The lab folder:** the Fablewood `art_lab/` folder, registered per library in `<home>/art_lab.json`. Its
  `spec.yaml` holds the styles, scenes, review checks and rubric. People edit it to iterate; the code only reads it.
- **Runs:** one new iteration of a scene per style. Every prompt is built the same way: the style direction and
  exclusions around one scene brief, so only the artistic language differs. A prompt that names a franchise is
  refused. Images go through `request.handle` with the key `lab/<scene>/<style>/i<n>`. Files are kept as
  `benchmarks/<scene folder>/<style>_i<n>.png`, and one log per item goes in `generation_logs/` (prompt, model, cost,
  spec version, review).
- **The reviewer:** a vision model (subscription CLIs) describes the picture, lists located defects named after the
  spec's checks, scores each rubric key 0–10 and writes a fix (what to change, what to keep). The weighted total is
  out of 100. "New iteration with this fix" feeds that fix into the next prompt.
- **Verdicts:** approve, refine or reject, a 1–5 rating and a comment go to `review_gallery/decisions.json`, only
  from a person. The gallery exports everything as JSON.
- **Not built yet** (later phases): model and environment sheets, master-frame edits for sequences, layered
  production tests, style locks.

## Next phases
2. Reader export: **a web reader only, for now** (owner, 2026-12-14): the approved Fablewood reading prototype, generalised, plus an app preview.
3. Art from briefs in the book's style family, with provenance (style, version, reference IDs, prompt version).
4. Character sheets (Character Studio) in the book's style.
5. Hotspot placement on finished art (owner: AI suggests, a person drags) and the page editor.
6. Bible §7 checks on the art (consistency, counts, targets, lettering, grayscale, crops, rubric 85).
7. Style trial (bible §8) and page sounds.

Narration stays a reserved slot (`Page.narration`) until the voice is chosen.
