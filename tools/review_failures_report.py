#!/usr/bin/env python3
"""Read local review rejections: uv run python tools/review_failures_report.py --project-root PATH."""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

from zotero_summarizer.settings import Settings
from zotero_summarizer.storage import review_failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, required=True, help='Selected Zotero Summarizer project')
    args = parser.parse_args()
    db_path = Settings.load(project_root=args.project_root, load_env=False).triage_db_path
    if not db_path.is_file():
        parser.exit(1, f'Triage database not found: {db_path}\n')
    try:
        rows = review_failures.recent(db_path, since=float('-inf'))
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f'Could not read review failures: {exc}\n')

    by_kind = Counter()
    by_field = Counter()
    records = []
    for row in rows:
        kind = row['failure_kind']
        fields = json.loads(row['fields'])
        details = json.loads(row.get('rejection_details', '{}'))
        by_kind[kind] += 1
        by_field.update((kind, field) for field in set(fields))
        records.append(dict(
            item_key=row['item_key'], failure_kind=kind, fields=fields,
            attempts=row['attempts'], last_failed_at=row['last_failed_at'],
            rejected_claims=details.get('rejected_claims', []), missing_literals=details.get('missing_literals', []),
        ))

    print(f'Stored failure rows: {len(rows)}')
    print('By failure_kind:')
    for kind, count in sorted(by_kind.items()):
        print(f'  {kind}: {count}')
    print('By failure_kind and field:')
    for (kind, field), count in sorted(by_field.items()):
        print(f'  {kind} / {field}: {count}')
    print('Latest rejection per row (JSON lines):')
    for record in records:
        print(json.dumps(record))


if __name__ == '__main__':
    main()
