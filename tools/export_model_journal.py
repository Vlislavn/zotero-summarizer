#!/usr/bin/env python3
"""Join local model decisions to current owner verdicts; export a long-form CSV."""
from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from zotero_summarizer.settings import Settings
from zotero_summarizer.storage.review_notes import alias_resolver

_COLUMNS = (
    'paper_key', 'ts', 'stage', 'kind', 'phase', 'attempt_id', 'content_sha256', 'text_length',
    'provider', 'model', 'model_version', 'prompt_schema_hash', 'tokens_in', 'tokens_out',
    'tokens_cached', 'seconds', 'usd_estimate', 'finish_reason', 'stage_features',
    'owner_label', 'owner_label_ts',
)


def _owner_labels(db: Path):
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.execute('BEGIN')
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        has_aliases = {'feed_key_aliases', 'feed_key_alias_ambiguities', 'processed_feed_items'} <= tables
        resolve = alias_resolver(conn) if has_aliases else lambda key: [key]
        rows = conn.execute("SELECT item_key, user_priority, created_at FROM label_verdicts WHERE source='user' "
                            'ORDER BY datetime(created_at) DESC, id DESC')
        labels = {}
        for key, label, ts in rows:
            for alias in resolve(key):
                labels.setdefault(alias, (label, ts))
        return labels


def _export(settings: Settings, output: Path) -> tuple[int, int]:
    journal = settings.model_journal_dir.resolve()
    if output.resolve().is_relative_to(journal):
        raise ValueError('Output must be outside the input journal directory')
    labels = _owner_labels(settings.triage_db_path)
    written, skipped = 0, 0
    fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=_COLUMNS)
        writer.writeheader()
        for path in sorted(journal.glob('????-??-??.jsonl')):
            if path.is_symlink():
                continue
            with path.open('rb') as source:
                for line in source:
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeError):
                        skipped += 1
                        continue
                    if (not line.endswith(b'\n') or not isinstance(row, dict) or row.get('schema_version') != 1
                            or not isinstance(row.get('paper_key'), str)):
                        skipped += 1
                        continue
                    verdict = labels.get(row['paper_key'])
                    if verdict is not None:
                        features = {name: row.get(name) for name in _COLUMNS[:-3]}
                        writer.writerow(dict(features, stage_features=json.dumps(row.get('decision'), ensure_ascii=False),
                                             owner_label=verdict[0], owner_label_ts=verdict[1]))
                        written += 1
    return written, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, required=True, help='Selected Zotero Summarizer project')
    parser.add_argument('--output', type=Path, required=True, help='New CSV path (never overwritten)')
    args = parser.parse_args()
    settings = Settings.load(project_root=args.project_root, load_env=False)
    try:
        written, skipped = _export(settings, args.output)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f'Export failed: {exc}\n')
    print(f'Wrote {written} owner-labelled rows; skipped {skipped} malformed/incomplete/unsupported lines.', file=sys.stderr)


if __name__ == '__main__':
    main()
