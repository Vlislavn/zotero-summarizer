#!/usr/bin/env python3
"""Read Today draft credit and verdicts: uv run python tools/interleave_report.py --project-root PATH."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from scipy.stats import binomtest

from zotero_summarizer.settings import Settings
from zotero_summarizer.storage.db_core import _connect_ro
from zotero_summarizer.storage.review_notes import alias_resolver

TEAMS = ("A", "B", "both", "none")
WANTED = ("must_read", "should_read")


def _timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _log_rows(log_dir: Path):
    for path in sorted(log_dir.glob("*.jsonl")):
        with path.open(encoding="utf-8") as handle:
            for i, line in enumerate(handle, 1):
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield row
                except ValueError:
                    print(f"Skipping malformed JSON: {path.name}:{i}", file=sys.stderr)


def _shown_members(log_dir: Path):
    """Return shown visit slots in time order, with their logged attribution and pending status."""
    members = {}
    shown = {}
    for row in _log_rows(log_dir):
        try:
            if row.get("event") == "today_slate" and row.get("ranker") == "interleave_v1":
                selected_at = _timestamp(row["ts"])
                for member in row["members"]:
                    if member.get("team") in TEAMS:
                        members[row["slate_id"], member["item_id"]] = (
                            selected_at, member.get("stable_feed_key") or member["item_key"], member["team"],
                            member.get("role") == "unreviewed",
                        )
            elif row.get("event") == "today_event" and row.get("kind") == "card_shown":
                slot = row["slate_id"], row["item_id"]
                stamp = _timestamp(row.get("client_ts") or row["ts"])
                shown[slot] = min(stamp, shown.get(slot, stamp))
        except (KeyError, TypeError, ValueError, AttributeError):
            print("Skipping malformed Today exposure record", file=sys.stderr)
    return sorted((max(shown[slot], selected_at), key, team, pending)
                  for slot, (selected_at, key, team, pending) in members.items() if slot in shown)


def _joined(db_path: Path, shown):
    with closing(_connect_ro(db_path, row_factory=None)) as conn:
        try:
            resolve = alias_resolver(conn)
        except sqlite3.OperationalError as exc:
            if "no such table:" not in str(exc):
                raise
            resolve = lambda key: [key]  # Older/minimal verdict stores have no alias graph.
        seen = set()
        labels = {key: (_timestamp(stamp), priority) for key, stamp, priority in conn.execute(
            "SELECT item_key, created_at, user_priority FROM label_verdicts WHERE source = 'user'"
        )}
        for shown_at, key, team, _ in shown:
            family = tuple(resolve(key))
            if family in seen:
                continue
            seen.add(family)
            latest = max((labels[k] for k in family if k in labels), default=None)
            yield key, team, latest[1] if latest and latest[0] >= shown_at else None


def _print_result(title: str, counts: Counter, *, reverse: bool = False) -> None:
    a, b = counts["A"], counts["B"]
    n = a + b
    p = f"{binomtest(a, n).pvalue:.6g}" if n else "n/a"
    winner = "tie" if a == b else "A" if (a > b) != reverse else "B"
    print(f"{title}: A={a}, B={b}, both={counts['both']}, none={counts['none']}, total={counts.total()}; "
          f"exclusive n={n}, exact two-sided p={p}, favors {winner}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True, help="Selected Zotero Summarizer project")
    args = parser.parse_args()
    settings = Settings.load(project_root=args.project_root, load_env=False)
    try:
        shown = _shown_members(settings.today_exposure_log_dir)
        joined = list(_joined(settings.triage_db_path, shown))
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"Could not read Today comparison: {exc}\n")

    verdicts = Counter(priority for _, _, priority in joined)
    print(f"Distinct draft-visit papers shown: {len(joined)}; "
          f"explicit post-display verdicts: {len(joined) - verdicts[None]}; "
          f"could_read: {verdicts['could_read']}; no eligible verdict: {verdicts[None]}")
    teams = Counter(team for _, team, _ in joined)
    print(f"A = goal_cos_v1; B = goal_lib_v1; both = shared or not drafted ({teams['both']}); "
          f"none = no ranker credited ({teams['none']})")
    pending = Counter(team for _, _, team, is_pending in shown if is_pending)
    pending_total = pending.total()
    if pending['none'] * 5 > pending_total:
        print(f"WARNING: {pending['none']}/{pending_total} shown pending cards across analysed visits "
              "had no ranker credited (more than 20%).")
    for group, priorities in (("Wanted (must/should)", WANTED), ("Don't read (fewer is better)", ("dont_read",))):
        rows = [(key, team, priority) for key, team, priority in joined if priority in priorities]
        for key, team, priority in rows:
            print(f"  {key}\t{priority}\t{team}")
        _print_result(group, Counter(team for _, team, _ in rows), reverse=priorities != WANTED)


if __name__ == "__main__":
    main()
