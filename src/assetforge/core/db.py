"""SQLite connection handling, explicit migrations and ID sequences.

The catalog stores metadata only; binaries live in the content-addressed object store.
Connections run in autocommit mode and writes use short `BEGIN IMMEDIATE` transactions,
so several agents can share one library: WAL gives concurrent readers and one writer.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from assetforge.core.util import utcnow
from assetforge.errors import StorageError

BUSY_TIMEOUT_MS = 30_000

SCHEMA_V1 = [
    "CREATE TABLE id_sequences (prefix TEXT PRIMARY KEY, value INTEGER NOT NULL)",
    """
    CREATE TABLE asset_files (
        sha256      TEXT PRIMARY KEY,
        rel_path    TEXT NOT NULL,
        ext         TEXT NOT NULL,
        mime_type   TEXT NOT NULL,
        kind        TEXT NOT NULL,
        size_bytes  INTEGER NOT NULL,
        width       INTEGER,
        height      INTEGER,
        has_alpha   INTEGER,
        frames      INTEGER,
        duration_ms INTEGER,
        sample_rate INTEGER,
        channels    INTEGER,
        extra       TEXT NOT NULL DEFAULT '{}',
        created_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE assets (
        id                 TEXT PRIMARY KEY,
        key                TEXT,
        name               TEXT NOT NULL,
        type               TEXT NOT NULL,
        description        TEXT NOT NULL DEFAULT '',
        scope              TEXT NOT NULL DEFAULT 'global'
                           CHECK (scope IN ('global', 'style', 'project')),
        project            TEXT,
        style              TEXT,
        status             TEXT NOT NULL DEFAULT 'approved'
                           CHECK (status IN ('candidate', 'approved', 'rejected', 'archived')),
        origin             TEXT NOT NULL DEFAULT 'import'
                           CHECK (origin IN ('import', 'procedural', 'ai', 'derived')),
        license            TEXT,
        commercial_use     TEXT NOT NULL DEFAULT 'unknown'
                           CHECK (commercial_use IN ('allowed', 'restricted', 'unknown')),
        attribution        TEXT,
        source_uri         TEXT,
        primary_variant_id TEXT,
        metadata           TEXT NOT NULL DEFAULT '{}',
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX idx_assets_project_key ON assets (ifnull(project, ''), key) WHERE key IS NOT NULL",
    "CREATE INDEX idx_assets_type ON assets (type)",
    "CREATE INDEX idx_assets_style ON assets (style)",
    "CREATE INDEX idx_assets_project ON assets (project)",
    """
    CREATE TABLE asset_variants (
        id                TEXT PRIMARY KEY,
        asset_id          TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        file_sha256       TEXT NOT NULL REFERENCES asset_files (sha256),
        label             TEXT NOT NULL,
        parent_variant_id TEXT REFERENCES asset_variants (id),
        params            TEXT NOT NULL DEFAULT '{}',
        original_filename TEXT,
        created_at        TEXT NOT NULL,
        UNIQUE (asset_id, label)
    )
    """,
    "CREATE INDEX idx_variants_file ON asset_variants (file_sha256)",
    "CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)",
    """
    CREATE TABLE asset_tags (
        asset_id TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        tag_id   INTEGER NOT NULL REFERENCES tags (id),
        PRIMARY KEY (asset_id, tag_id)
    )
    """,
    "CREATE INDEX idx_asset_tags_tag ON asset_tags (tag_id)",
    """
    CREATE TABLE collections (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL UNIQUE,
        kind        TEXT NOT NULL DEFAULT 'custom',
        description TEXT NOT NULL DEFAULT '',
        project     TEXT,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE collection_assets (
        collection_id TEXT NOT NULL REFERENCES collections (id) ON DELETE CASCADE,
        asset_id      TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        added_at      TEXT NOT NULL,
        PRIMARY KEY (collection_id, asset_id)
    )
    """,
    "CREATE INDEX idx_collection_assets_asset ON collection_assets (asset_id)",
    """
    CREATE TABLE generation_jobs (
        id          TEXT PRIMARY KEY,
        kind        TEXT NOT NULL,
        status      TEXT NOT NULL
                    CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
        fingerprint TEXT,
        request     TEXT NOT NULL DEFAULT '{}',
        provider    TEXT,
        model       TEXT,
        asset_id    TEXT REFERENCES assets (id),
        result      TEXT NOT NULL DEFAULT '{}',
        error       TEXT,
        cost_usd    REAL,
        attempts    INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_jobs_fingerprint ON generation_jobs (fingerprint)",
    "CREATE INDEX idx_jobs_status ON generation_jobs (status)",
    """
    CREATE TABLE asset_lineage (
        id                 INTEGER PRIMARY KEY,
        asset_id           TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        related_asset_id   TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        relation           TEXT NOT NULL
                           CHECK (relation IN ('derived_from', 'edited_from', 'variant_of', 'source_of')),
        variant_id         TEXT,
        related_variant_id TEXT,
        created_at         TEXT NOT NULL,
        UNIQUE (asset_id, related_asset_id, relation)
    )
    """,
    "CREATE INDEX idx_lineage_related ON asset_lineage (related_asset_id)",
    """
    CREATE TABLE project_usage (
        project    TEXT NOT NULL,
        asset_id   TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        variant_id TEXT NOT NULL REFERENCES asset_variants (id) ON DELETE CASCADE,
        usage_key  TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (project, asset_id, variant_id)
    )
    """,
    "CREATE INDEX idx_usage_asset ON project_usage (asset_id)",
    """
    CREATE TABLE style_profiles (
        id                  TEXT PRIMARY KEY,
        name                TEXT NOT NULL UNIQUE,
        description         TEXT NOT NULL DEFAULT '',
        palette             TEXT NOT NULL DEFAULT '[]',
        instructions        TEXT NOT NULL DEFAULT '',
        reference_asset_ids TEXT NOT NULL DEFAULT '[]',
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE asset_events (
        id         INTEGER PRIMARY KEY,
        asset_id   TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        event      TEXT NOT NULL,
        data       TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_events_asset ON asset_events (asset_id)",
    """
    CREATE VIRTUAL TABLE assets_fts USING fts5 (
        asset_id UNINDEXED, name, key, tags, description, type, style,
        tokenize = 'porter unicode61 remove_diacritics 2'
    )
    """,
]

# Phase 06: job queue leases, budget reservations, shared settings, cross-process rate limiting.
SCHEMA_V2 = [
    "ALTER TABLE generation_jobs ADD COLUMN lease_owner TEXT",
    "ALTER TABLE generation_jobs ADD COLUMN lease_expires_at REAL",
    "ALTER TABLE generation_jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE generation_jobs ADD COLUMN run_after REAL",
    "ALTER TABLE generation_jobs ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 3",
    "ALTER TABLE generation_jobs ADD COLUMN estimated_cost_usd REAL",
    "CREATE INDEX idx_jobs_queue ON generation_jobs (status, kind, priority, created_at)",
    "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)",
    """
    CREATE TABLE provider_slots (
        provider   TEXT NOT NULL,
        slot       INTEGER NOT NULL,
        owner      TEXT NOT NULL,
        expires_at REAL NOT NULL,
        PRIMARY KEY (provider, slot)
    )
    """,
    "CREATE TABLE rate_buckets (provider TEXT PRIMARY KEY, tokens REAL NOT NULL, updated_at REAL NOT NULL)",
]

# Token usage metering and internet-refreshed model pricing.
SCHEMA_V3 = [
    """
    CREATE TABLE usage_records (
        id                  INTEGER PRIMARY KEY,
        created_at          TEXT NOT NULL,
        provider            TEXT NOT NULL,
        model               TEXT NOT NULL,
        operation           TEXT NOT NULL,
        job_id              TEXT,
        project             TEXT,
        quality             TEXT,
        size                TEXT,
        images              INTEGER NOT NULL DEFAULT 0,
        input_text_tokens   INTEGER NOT NULL DEFAULT 0,
        input_image_tokens  INTEGER NOT NULL DEFAULT 0,
        output_image_tokens INTEGER NOT NULL DEFAULT 0,
        output_text_tokens  INTEGER NOT NULL DEFAULT 0,
        total_tokens        INTEGER NOT NULL DEFAULT 0,
        cost_usd            REAL,
        estimated_cost_usd  REAL,
        price_source        TEXT,
        rates               TEXT NOT NULL DEFAULT '{}',
        raw_usage           TEXT NOT NULL DEFAULT '{}'
    )
    """,
    "CREATE INDEX idx_usage_records_time ON usage_records (created_at)",
    "CREATE INDEX idx_usage_records_model ON usage_records (provider, model, quality, size)",
    "CREATE UNIQUE INDEX idx_usage_records_job ON usage_records (job_id) WHERE job_id IS NOT NULL",
    """
    CREATE TABLE pricing_snapshots (
        id         INTEGER PRIMARY KEY,
        source     TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        models     TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE price_overrides (
        model      TEXT NOT NULL,
        field      TEXT NOT NULL,
        value      REAL NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (model, field)
    )
    """,
]

# Discovery metadata, visual features for similarity search, and per-project art direction.
# The FTS table gains columns, so it is recreated; Library refills it when it finds it out of step.
SCHEMA_V4 = [
    "ALTER TABLE assets ADD COLUMN category TEXT",
    "ALTER TABLE assets ADD COLUMN subcategory TEXT",
    "ALTER TABLE assets ADD COLUMN theme TEXT",
    "ALTER TABLE assets ADD COLUMN genre TEXT",
    "CREATE INDEX idx_assets_category ON assets (category)",
    "CREATE INDEX idx_assets_genre ON assets (genre)",
    "ALTER TABLE asset_files ADD COLUMN aspect REAL",
    "ALTER TABLE asset_files ADD COLUMN alpha_fraction REAL",
    "ALTER TABLE asset_files ADD COLUMN mean_luma REAL",
    "ALTER TABLE asset_files ADD COLUMN colors TEXT",
    "ALTER TABLE asset_files ADD COLUMN dhash TEXT",
    "DROP TABLE assets_fts",
    """
    CREATE VIRTUAL TABLE assets_fts USING fts5 (
        asset_id UNINDEXED, name, key, tags, description, type, style, category, theme, genre, colors, tech,
        tokenize = 'porter unicode61 remove_diacritics 2'
    )
    """,
    """
    CREATE TABLE art_profiles (
        project             TEXT PRIMARY KEY,
        direction           TEXT NOT NULL DEFAULT '{}',
        reference_asset_ids TEXT NOT NULL DEFAULT '[]',
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL
    )
    """,
]

# Parts of a larger asset (frames cut from a sprite sheet) point at it, so browsing can show them under it.
SCHEMA_V5 = [
    "ALTER TABLE assets ADD COLUMN parent_asset_id TEXT",
    "CREATE INDEX idx_assets_parent ON assets (parent_asset_id)",
    """
    UPDATE assets SET parent_asset_id = json_extract(metadata, '$.frame.sheet')
    WHERE json_extract(metadata, '$.frame.sheet') IN (SELECT id FROM assets)
    """,
]

# Audio features for discovery (audio/features.py) and per-game sound direction (sound.py).
SCHEMA_V6 = [
    "ALTER TABLE asset_files ADD COLUMN audio TEXT",
    """
    CREATE TABLE sound_profiles (
        project    TEXT PRIMARY KEY,
        direction  TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
]

# Durable records of long work (core/tasks.py): started by the app, the CLI or a script, visible in the app's Activity
# centre, never left "running" after their process is gone (heartbeat + pid). Times are epoch seconds.
SCHEMA_V7 = [
    """
    CREATE TABLE tasks (
        id               TEXT PRIMARY KEY,
        kind             TEXT NOT NULL,
        title            TEXT NOT NULL DEFAULT '',
        story            TEXT,
        project          TEXT,
        state            TEXT NOT NULL,
        steps            TEXT NOT NULL DEFAULT '[]',
        progress         REAL,
        message          TEXT,
        started_by       TEXT NOT NULL DEFAULT 'script',
        pid              INTEGER,
        host             TEXT,
        command          TEXT,
        request          TEXT,
        locks            TEXT NOT NULL DEFAULT '[]',
        cancellable      INTEGER NOT NULL DEFAULT 0,
        retryable        INTEGER NOT NULL DEFAULT 0,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        error            TEXT,
        result           TEXT,
        result_link      TEXT,
        log              TEXT NOT NULL DEFAULT '[]',
        created_at       REAL NOT NULL,
        started_at       REAL,
        ended_at         REAL,
        heartbeat_at     REAL,
        updated_at       REAL NOT NULL,
        rev              INTEGER NOT NULL DEFAULT 1
    )
    """,
    "CREATE INDEX idx_tasks_state ON tasks (state)",
    "CREATE INDEX idx_tasks_story ON tasks (story, state)",
]

# One asset may serve several keys in one project (a story reused one library sound for two cues): the usage key joins
# the primary key, so recording the second no longer overwrites the first. '' = no key (read back as None).
SCHEMA_V8 = [
    """
    CREATE TABLE project_usage_v8 (
        project    TEXT NOT NULL,
        asset_id   TEXT NOT NULL REFERENCES assets (id) ON DELETE CASCADE,
        variant_id TEXT NOT NULL REFERENCES asset_variants (id) ON DELETE CASCADE,
        usage_key  TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        PRIMARY KEY (project, asset_id, variant_id, usage_key)
    )
    """,
    "INSERT INTO project_usage_v8 SELECT project, asset_id, variant_id, ifnull(usage_key, ''), created_at FROM project_usage",
    "DROP TABLE project_usage",
    "ALTER TABLE project_usage_v8 RENAME TO project_usage",
    "CREATE INDEX idx_usage_asset ON project_usage (asset_id)",
    "CREATE INDEX idx_usage_key ON project_usage (project, usage_key)",
]

# Narration (text-to-speech) in provider batches: one row per remote batch (its generation job carries the cost and
# the budget reservation) and one row per page take, keyed by its fingerprint, so nothing is lost or paid for twice.
SCHEMA_V9 = [
    """
    CREATE TABLE tts_batches (
        job_id       TEXT PRIMARY KEY REFERENCES generation_jobs (id),
        provider     TEXT NOT NULL,
        model        TEXT NOT NULL,
        tier         TEXT NOT NULL CHECK (tier IN ('batch', 'standard')),
        display_name TEXT NOT NULL UNIQUE,
        remote_name  TEXT,
        phase        TEXT NOT NULL CHECK (phase IN ('submitting', 'submitted', 'downloaded', 'done', 'failed')),
        remote_state TEXT,
        keys         TEXT NOT NULL DEFAULT '[]',
        dir          TEXT NOT NULL,
        project      TEXT,
        created_at   TEXT NOT NULL,
        submitted_at TEXT,
        polled_at    TEXT,
        ended_at     TEXT,
        error        TEXT
    )
    """,
    "CREATE INDEX idx_tts_batches_phase ON tts_batches (phase)",
    """
    CREATE TABLE tts_items (
        key          TEXT PRIMARY KEY,
        book         TEXT NOT NULL,
        page         INTEGER NOT NULL,
        voice        TEXT NOT NULL,
        model        TEXT NOT NULL,
        request      TEXT NOT NULL,
        target       TEXT NOT NULL,
        words        INTEGER NOT NULL DEFAULT 0,
        status       TEXT NOT NULL CHECK (status IN ('queued', 'in_batch', 'succeeded', 'failed')),
        batch_id     TEXT,
        attempts     INTEGER NOT NULL DEFAULT 0,
        error        TEXT,
        seconds      REAL,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        audio_tokens INTEGER NOT NULL DEFAULT 0,
        cost_usd     REAL,
        sha256       TEXT,
        created_at   TEXT NOT NULL,
        updated_at   TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_tts_items_status ON tts_items (status, model)",
    "CREATE INDEX idx_tts_items_book ON tts_items (book, page)",
    "ALTER TABLE usage_records ADD COLUMN output_audio_tokens INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE usage_records ADD COLUMN audio_ms INTEGER NOT NULL DEFAULT 0",
]

# Append (version, statements) pairs; never edit a migration that has shipped.
MIGRATIONS: list[tuple[int, list[str]]] = [(1, SCHEMA_V1), (2, SCHEMA_V2), (3, SCHEMA_V3), (4, SCHEMA_V4),
                                           (5, SCHEMA_V5), (6, SCHEMA_V6), (7, SCHEMA_V7), (8, SCHEMA_V8),
                                           (9, SCHEMA_V9)]  # fmt: skip
SCHEMA_VERSION = MIGRATIONS[-1][0]


def connect(path: Path, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """`check_same_thread=False` lets a pool hand one connection to different threads (never concurrently)."""
    try:
        conn = sqlite3.connect(
            path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=check_same_thread
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        _enable_wal(conn)
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
    except sqlite3.Error as exc:
        raise StorageError(f"Cannot open catalog {path}: {exc}", catalog=str(path)) from exc
    return conn


def _enable_wal(conn: sqlite3.Connection) -> None:
    """WAL is persistent, so only the very first opener switches it on. That switch needs an
    exclusive lock and SQLite does not retry it through the busy handler, so several agents
    creating a fresh library at once would otherwise see 'database is locked'."""
    deadline = time.monotonic() + BUSY_TIMEOUT_MS / 1000
    delay = 0.01
    while True:
        try:
            if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) and "busy" not in str(exc) or time.monotonic() > deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.25)


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A short write transaction. Never hold one across slow work such as API calls."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def migrate(conn: sqlite3.Connection) -> int:
    with transaction(conn):
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        current = conn.execute("SELECT ifnull(max(version), 0) FROM schema_migrations").fetchone()[0]
        if current > SCHEMA_VERSION:
            raise StorageError(
                f"Catalog schema v{current} is newer than this AssetForge supports (v{SCHEMA_VERSION}); upgrade AssetForge",
                schema_version=current,
            )
        for version, statements in MIGRATIONS:
            if version <= current:
                continue
            for statement in statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (version, utcnow())
            )
    return SCHEMA_VERSION


def next_id(conn: sqlite3.Connection, prefix: str, width: int = 5) -> str:
    """Stable, human-friendly sequential IDs like ast_00241. Call inside a transaction."""
    value = conn.execute(
        "INSERT INTO id_sequences (prefix, value) VALUES (?, 1) "
        "ON CONFLICT (prefix) DO UPDATE SET value = value + 1 RETURNING value",
        (prefix,),
    ).fetchone()[0]
    return f"{prefix}_{value:0{width}d}"
