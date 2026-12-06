from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from zotero_summarizer.settings import Settings
from zotero_summarizer.storage import db_core, repositories


@dataclass(frozen=True)
class Migration:
    """One ordered, gated schema step. ``apply`` runs inside a transaction the
    runner commits; it must not commit/close the connection itself."""

    version: int
    name: str
    apply: Callable[[sqlite3.Connection], None]


def _migration_baseline_triage(conn: sqlite3.Connection) -> None:
    repositories.apply_schema(conn)


def _migration_baseline_corpus(_conn: sqlite3.Connection) -> None:
    # The corpus schema is owned by EmbeddingCache's constructor (run before the
    # migration runner), so this baseline step only records the version. Future
    # corpus schema changes append a new numbered step here.
    return None


def _migration_offline_sync(conn: sqlite3.Connection) -> None:
    from zotero_summarizer.storage._repo_sync import apply_sync_schema

    apply_sync_schema(conn)


def _migration_reconcile_triage_schema(conn: sqlite3.Connection) -> None:
    """Converge databases whose old v1 marker predates later baseline columns."""
    repositories.apply_schema(conn)


def _migration_corpus_encoder_identity(conn: sqlite3.Connection) -> None:
    # NULL deliberately marks legacy/fallback vectors as unverified, not current.
    conn.execute("ALTER TABLE corpus_embeddings ADD COLUMN encoder_id TEXT")
    conn.execute("ALTER TABLE goal_embeddings ADD COLUMN encoder_id TEXT")


def _migration_corpus_paper_identity(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE corpus_embeddings ADD COLUMN doi TEXT NOT NULL DEFAULT ''")


def _migration_label_mirror_receipts(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE label_mirror_receipts ("
        "revision INTEGER PRIMARY KEY REFERENCES sync_changes(revision))"
    )
    conn.execute("DROP TRIGGER sync_label_update")
    conn.execute("""
        CREATE TRIGGER sync_label_update AFTER UPDATE ON label_verdicts
        WHEN OLD.user_priority IS NOT NEW.user_priority
          OR OLD.comment IS NOT NEW.comment OR OLD.source IS NOT NEW.source
          OR OLD.original_derived_priority IS NOT NEW.original_derived_priority BEGIN
          INSERT INTO sync_changes(item_key, field, value, comment, source)
          VALUES (NEW.item_key, 'verdict', NEW.user_priority, NEW.comment, NEW.source);
        END
    """)


def _migration_review_training_sample(conn: sqlite3.Connection) -> None:
    if "training_sample_json" not in db_core.table_columns(conn, "label_verdicts"):
        conn.execute("ALTER TABLE label_verdicts ADD COLUMN training_sample_json TEXT")


def _migration_sync_resolution_index(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sync_mutations_resolution "
        "ON sync_mutations(resolves_mutation_id)"
    )


def _migration_review_questions(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE review_questions (
            submission_id TEXT NOT NULL PRIMARY KEY,
            item_key TEXT NOT NULL,
            question TEXT NOT NULL,
            origin TEXT NOT NULL CHECK(origin IN ('typed', 'preset')),
            preset_id TEXT,
            submitted_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    conn.execute(
        "CREATE INDEX idx_review_questions_paper_time "
        "ON review_questions(item_key, submitted_at, submission_id)"
    )
    conn.execute(
        """CREATE TRIGGER review_questions_immutable
           BEFORE UPDATE ON review_questions
           BEGIN SELECT RAISE(ABORT, 'review questions are immutable'); END"""
    )

def _migration_review_note_projection(conn: sqlite3.Connection) -> None:
    from zotero_summarizer.storage.review_note_projection_schema import apply

    apply(conn)


def _migration_saved_telegram_news(conn: sqlite3.Connection) -> None:
    from zotero_summarizer.storage.research_feed_telegram import apply_schema

    apply_schema(conn)


def _migration_generated_write_review(conn: sqlite3.Connection) -> None:
    from zotero_summarizer.storage.pending_actions import apply_schema

    apply_schema(conn)


def _migration_combined_live_review(conn: sqlite3.Connection) -> None:
    from zotero_summarizer.storage import pending_actions, research_feed_telegram

    columns = db_core.table_columns(conn, "pending_changes")
    triggers = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    pending = [name in columns for name in ("proposal_json", "audit_json", "backup_path")]
    pending += [name in triggers for name in ("pending_generated_immutable", "pending_generated_no_delete")]
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    live = ["initial_window_committed" in db_core.table_columns(conn, "research_feed_telegram_channels")]
    live += [name in tables for name in ("research_feed_telegram_bindings", "research_feed_telegram_account")]
    if (any(pending) and not all(pending)) or (any(live) and not all(live)):
        raise ValueError("incomplete experimental version-12 schema footprint")
    if not all(pending):
        pending_actions.apply_schema(conn)
    if not all(live):
        research_feed_telegram.apply_live_schema(conn)


def _migration_telegram_conversations(conn: sqlite3.Connection) -> None:
    from zotero_summarizer.storage.research_feed_conversations import apply_schema

    apply_schema(conn)


def _migration_verdict_reason_chips(conn: sqlite3.Connection) -> None:
    """One-tap Today reason chips (#37): a nullable column on the verdict row.

    Same shape as v7's ``training_sample_json``. NULL = no reason given; a fresh
    verdict without chips re-writes it to NULL (the decision owns its reasons)."""
    if "reasons_json" not in db_core.table_columns(conn, "label_verdicts"):
        conn.execute("ALTER TABLE label_verdicts ADD COLUMN reasons_json TEXT")


def _migration_verdict_proposal(conn: sqlite3.Connection) -> None:
    """App proposal at decision time (#224): a nullable JSON column on the verdict row.

    NULL = no snapshot (old rows, machine writes). Additive; old builds ignore it."""
    if "proposal_json" not in db_core.table_columns(conn, "label_verdicts"):
        conn.execute("ALTER TABLE label_verdicts ADD COLUMN proposal_json TEXT")


def _migration_telegram_post_reasons(conn: sqlite3.Connection) -> None:
    """One-tap 'не подошло' reasons on a Telegram post (#112): a nullable JSON column.

    NULL = not rejected; ``{"chips": [...], "v": 1}`` = rejected (chips may be empty)."""
    if "reasons_json" not in db_core.table_columns(conn, "research_feed_telegram_posts"):
        conn.execute("ALTER TABLE research_feed_telegram_posts ADD COLUMN reasons_json TEXT")


def _migration_rss_fetch_watermark(conn: sqlite3.Connection) -> None:
    """Per-feed fetch progress (#161): newest confirmed-complete item time + an
    'incomplete fetch' flag. Nullable/defaulted, so old rows keep working."""
    cols = db_core.table_columns(conn, "rss_feeds")
    if not cols:  # table not created yet (partial legacy DB): baseline creates it with the columns
        return
    if "fetch_watermark" not in cols:
        conn.execute("ALTER TABLE rss_feeds ADD COLUMN fetch_watermark TEXT")
    if "fetch_incomplete" not in cols:
        conn.execute("ALTER TABLE rss_feeds ADD COLUMN fetch_incomplete INTEGER NOT NULL DEFAULT 0")


def _migration_review_feedback(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS review_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_key TEXT NOT NULL,
            reviewed_at TEXT NOT NULL,
            generation_sha256 TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            chips_json TEXT NOT NULL DEFAULT '[]',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(item_key, reviewed_at)
        )"""
    )


def _migration_review_feedback_parts(conn: sqlite3.Connection) -> None:
    """Per-part feedback (#110): ``fields_json`` = ``{part: {chips, note, shown, at}}`` (or a
    ``{withdrawn, at}`` tombstone); the older chips/note columns stay the whole-review part."""
    if "fields_json" not in db_core.table_columns(conn, "review_feedback"):
        conn.execute("ALTER TABLE review_feedback ADD COLUMN fields_json TEXT NOT NULL DEFAULT '{}'")


def _migration_today_evidence(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE today_evidence (
            feed_key TEXT PRIMARY KEY, revision TEXT NOT NULL, run_id INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('queued', 'running', 'done', 'unavailable')),
            reason TEXT, facts_json TEXT, coverage TEXT NOT NULL DEFAULT 'none',
            checked_at TEXT, cloud_attempted INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("CREATE INDEX today_evidence_run_idx ON today_evidence(run_id, state)")
    conn.execute("""
        CREATE TABLE today_evidence_run (
            slot INTEGER PRIMARY KEY CHECK(slot = 1), run_id INTEGER NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, stopped_reason TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE today_evidence_usage (
            day TEXT PRIMARY KEY, papers INTEGER NOT NULL DEFAULT 0,
            reserved_microusd INTEGER NOT NULL DEFAULT 0
        )
    """)


def _migration_gate_audit(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE gate_audit_days (
            day TEXT PRIMARY KEY, cutoff TEXT NOT NULL, through_id INTEGER NOT NULL,
            snapshot_json TEXT NOT NULL
        )
    """)


# Append-only, version-ordered. To change the schema, add a new Migration with
# the next version number — never edit a shipped one or add inline ALTERs.
def _migration_review_failures(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS review_failures (
            item_key TEXT NOT NULL,
            input_identity TEXT NOT NULL,
            source_path TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            failure_kind TEXT NOT NULL,
            fields TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 1,
            last_failed_at REAL NOT NULL,
            PRIMARY KEY (item_key, input_identity)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_review_failures_time ON review_failures(last_failed_at)")


def _migration_review_failure_details(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE review_failures ADD COLUMN rejection_details TEXT NOT NULL DEFAULT '{}'")


TRIAGE_MIGRATIONS: list[Migration] = [
    Migration(1, "baseline_schema", _migration_baseline_triage),
    Migration(2, "offline_mutation_sync", _migration_offline_sync),
    Migration(3, "reconcile_triage_schema", _migration_reconcile_triage_schema),
    Migration(4, "corpus_encoder_alignment", _migration_baseline_corpus),
    Migration(5, "label_mirror_receipts", _migration_label_mirror_receipts),
    Migration(6, "corpus_paper_identity_alignment", _migration_baseline_corpus),
    Migration(7, "review_training_sample", _migration_review_training_sample),
    Migration(8, "sync_resolution_index", _migration_sync_resolution_index),
    Migration(9, "review_questions", _migration_review_questions),
    Migration(10, "review_note_projection", _migration_review_note_projection),
    Migration(11, "saved_telegram_news", _migration_saved_telegram_news),
    Migration(12, "generated_write_review", _migration_generated_write_review),
    Migration(13, "combined_live_telegram_review", _migration_combined_live_review),
    Migration(14, "telegram_conversation_snapshots", _migration_telegram_conversations),
    Migration(15, "verdict_reason_chips", _migration_verdict_reason_chips),
    Migration(16, "telegram_post_reasons", _migration_telegram_post_reasons),
    Migration(17, "rss_fetch_watermark", _migration_rss_fetch_watermark),
    Migration(18, "verdict_proposal_snapshot", _migration_verdict_proposal),
    Migration(19, "review_feedback", _migration_review_feedback),
    Migration(20, "review_feedback_parts", _migration_review_feedback_parts),
    Migration(21, "today_evidence", _migration_today_evidence),
    Migration(22, "gate_audit", _migration_gate_audit),
    Migration(23, "review_failures", _migration_review_failures),
    Migration(24, "review_failure_details", _migration_review_failure_details),
]
CORPUS_MIGRATIONS: list[Migration] = [
    Migration(1, "baseline_embedding_cache", _migration_baseline_corpus),
    Migration(2, "sync_version_alignment", _migration_baseline_corpus),
    Migration(3, "triage_reconcile_alignment", _migration_baseline_corpus),
    Migration(4, "corpus_encoder_identity", _migration_corpus_encoder_identity),
    Migration(5, "label_mirror_alignment", _migration_baseline_corpus),
    Migration(6, "corpus_paper_identity", _migration_corpus_paper_identity),
    Migration(7, "review_training_alignment", _migration_baseline_corpus),
    Migration(8, "sync_resolution_index_alignment", _migration_baseline_corpus),
    Migration(9, "review_questions_alignment", _migration_baseline_corpus),
    Migration(10, "review_note_projection_alignment", _migration_baseline_corpus),
    Migration(11, "saved_telegram_news_alignment", _migration_baseline_corpus),
    Migration(12, "generated_write_review_alignment", _migration_baseline_corpus),
    Migration(13, "combined_live_telegram_review_alignment", _migration_baseline_corpus),
    Migration(14, "telegram_conversation_snapshots_alignment", _migration_baseline_corpus),
    Migration(15, "verdict_reason_chips_alignment", _migration_baseline_corpus),
    Migration(16, "telegram_post_reasons_alignment", _migration_baseline_corpus),
    Migration(17, "rss_fetch_watermark_alignment", _migration_baseline_corpus),
    Migration(18, "verdict_proposal_snapshot_alignment", _migration_baseline_corpus),
    Migration(19, "review_feedback_alignment", _migration_baseline_corpus),
    Migration(20, "review_feedback_parts_alignment", _migration_baseline_corpus),
    Migration(21, "today_evidence_alignment", _migration_baseline_corpus),
    Migration(22, "gate_audit_alignment", _migration_baseline_corpus),
    Migration(23, "review_failures_alignment", _migration_baseline_corpus),
    Migration(24, "review_failure_details_alignment", _migration_baseline_corpus),
]

# Both namespaces advance in lockstep so one reported target stays meaningful;
# a store unaffected by a schema step receives a named no-op version marker.
SCHEMA_VERSION = max(m.version for m in (*TRIAGE_MIGRATIONS, *CORPUS_MIGRATIONS))


@dataclass(frozen=True)
class MigrationResult:
    triage_db_path: Path
    corpus_db_path: Path
    schema_version: int


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            namespace   TEXT PRIMARY KEY,
            version     INTEGER NOT NULL,
            applied_at  TEXT DEFAULT (datetime('now'))
        )
        """
    )


def current_version(conn: sqlite3.Connection, namespace: str) -> int:
    row = conn.execute(
        "SELECT version FROM schema_migrations WHERE namespace = ?",
        (namespace,),
    ).fetchone()
    return int(row[0]) if row else 0


def _record_version(conn: sqlite3.Connection, namespace: str, version: int) -> None:
    conn.execute(
        """
        INSERT INTO schema_migrations (namespace, version)
        VALUES (?, ?)
        ON CONFLICT(namespace) DO UPDATE SET
            version = excluded.version,
            applied_at = datetime('now')
        """,
        (namespace, version),
    )


def run_migrations(db_path: Path, namespace: str, migrations: list[Migration]) -> int:
    """Apply every migration whose version exceeds the recorded one, in order.

    Each step + its version bump commit together, so an interrupted run leaves
    the DB at the last fully-applied version (never half-migrated).
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = db_core._connect_to(db_path)
    try:
        _ensure_migrations_table(conn)
        conn.commit()
        applied = current_version(conn, namespace)
        for migration in sorted(migrations, key=lambda m: m.version):
            if migration.version <= applied:
                continue
            conn.execute("BEGIN IMMEDIATE")
            applied = current_version(conn, namespace)
            if migration.version > applied:
                migration.apply(conn)
                _record_version(conn, namespace, migration.version)
                applied = migration.version
            conn.commit()
        return applied
    finally:
        conn.close()


def migrate_existing(settings: Settings | None = None) -> MigrationResult:
    """Initialize or upgrade local SQLite stores in place.

    Existing ``triage_history.db`` and ``corpus_cache.db`` files are reused.
    Migrations are additive and version-gated via the ``schema_migrations``
    table, so re-running is a no-op once the DB is at ``SCHEMA_VERSION``.
    A DB already above this build's ``SCHEMA_VERSION`` (e.g. after rolling
    code back) is left untouched; older code ignores the extra nullable columns.
    """
    from zotero_summarizer.storage.corpus import EmbeddingCache

    effective_settings = settings or Settings.load()
    effective_settings.data_dir.mkdir(parents=True, exist_ok=True)

    run_migrations(effective_settings.triage_db_path, "triage", TRIAGE_MIGRATIONS)

    # Construction initializes and migrates corpus tables without re-embedding.
    EmbeddingCache(
        effective_settings.corpus_db_path, "sentence-transformers/all-MiniLM-L6-v2"
    )

    return MigrationResult(
        triage_db_path=effective_settings.triage_db_path,
        corpus_db_path=effective_settings.corpus_db_path,
        schema_version=SCHEMA_VERSION,
    )
