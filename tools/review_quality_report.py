#!/usr/bin/env python3
"""Daily review-quality monitor (read-only): uv run python tools/review_quality_report.py --project-root PATH [--days N]."""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import yaml

from zotero_summarizer.settings import Settings

D_JUMP_PP = 5.0            # alert: day D share above the prior-7-day pool by this many points
RUNAWAY_SHARE = 0.10       # alert: calls with tokens_out > max_tokens above this share of a provider's seconds
MIN_DAY, MIN_BASE = 5, 10  # graded reviews needed in the day / in the baseline before a D-share alert can fire

# X-vs-X metric defects, same definition as the parsing audit: "95.65% vs 95.65%" or "BM25 vs BM25".
_NUM = r'[-+]?\d+(?:[.,]\d+)?'
_PAIR = re.compile(rf'(?<![\w.])({_NUM})\s*(?:%|percent)?\s+(?:vs\.?|versus)\s+({_NUM})\s*(?:%|percent)?(?![\w.]*\d)(?!\s*(?:to|-|–|—)\s*\d)', re.I)
_LEAD = re.compile(r'^\s*([^:]+?)\s+(?:vs\.?|versus)\s+([^:]+?)(?:\s+(?:on|in|for|at|across|with)\s|:|,|\(|$)', re.I)


def _norm(text: str) -> str:
    return re.sub(r'\s+', ' ', text.casefold()).strip(' .')


def x_vs_x(metric: object) -> bool:
    if not isinstance(metric, str):
        return False
    same = any(float(a.replace(',', '.')) == float(b.replace(',', '.')) for a, b in _PAIR.findall(metric))
    lead = _LEAD.match(metric)
    return same or bool(lead and _norm(lead.group(1)) == _norm(lead.group(2)))


def _dedup(reviews: dict) -> dict:
    """One review per paper (review_identity.source_sha256); the feed key is preferred over its native twin."""
    best: dict = {}
    for key in sorted(reviews, key=lambda k: (not k.startswith('feed:'), k)):
        best.setdefault((reviews[key].get('review_identity') or {}).get('source_sha256') or key, key)
    return {key: reviews[key] for key in best.values()}


def _arm(review: dict) -> str:
    window, provider = review.get('text_window') or {}, (review.get('provenance') or {}).get('provider') or '?'
    return f"{provider}/{'whole' if window.get('whole_body') else 'window' if window.get('cap') is not None else 'nowin'}"


def _is_cut(review: dict) -> bool:
    window = review.get('text_window') or {}
    return isinstance(window.get('cap'), int) and isinstance(window.get('body'), int) and window['cap'] < window['body']


def _record(review: dict) -> dict:
    quality, window = review.get('quality') or {}, review.get('text_window') or {}
    metrics = ((review.get('digest') or {}).get('parameters') or {}).get('metrics') or []
    return dict(day=(review.get('reviewed_at') or '')[:10], arm=_arm(review), grade=quality.get('grade') or '',
                applicable=quality.get('coverage_applicable'), cut=_is_cut(review), marked=bool(window.get('note')),
                seconds=(review.get('timings') or {}).get('total_seconds'), xvx=sum(x_vs_x(m) for m in metrics))


def _read_journal(directory: Path):
    for path in sorted(directory.glob('????-??-??.jsonl')):
        if path.is_symlink():
            continue
        for line in path.read_bytes().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get('schema_version') == 1 and isinstance(row.get('ts'), str):
                yield row


def _call_stats(rows, max_tokens: dict[str, int]) -> dict:
    """Per (day, provider): model calls, seconds, runaway calls/seconds, numeric-preflight and verifier rejections."""
    provider_of = {r.get('attempt_id'): r['provider'] for r in rows if r.get('kind') == 'model' and r.get('provider')}
    out: dict = defaultdict(lambda: defaultdict(float))
    for row in rows:
        provider = row.get('provider') or provider_of.get(row.get('attempt_id')) or '?'
        stat = out[(row['ts'][:10], provider)]
        if row.get('kind') == 'model' and isinstance(row.get('seconds'), (int, float)):
            stat['calls'] += 1
            stat['seconds'] += row['seconds']
            limit = max_tokens.get(provider)
            if limit and isinstance(row.get('tokens_out'), int) and row['tokens_out'] > limit:
                stat['runaway'] += 1
                stat['runaway_s'] += row['seconds']
        elif row.get('kind') == 'rule' and row.get('stage') == 'verifier':
            decision = row.get('decision') or {}
            if decision.get('reason') == 'numeric_preflight':
                stat['numeric'] += 1
            elif decision.get('status') == 'rejected':
                stat['verifier'] += 1
    return out


def _share(grades: list[str]) -> tuple[int, int]:
    graded = [g for g in grades if g in ('A', 'B', 'C', 'D')]
    return sum(g == 'D' for g in graded), len(graded)


def _arm_rows(records: list[dict], days: list[str]) -> list[tuple]:
    rows = []
    for arm in sorted({r['arm'] for r in records}) + ['ALL']:
        for day in days + ['window']:
            sel = [r for r in records if (arm == 'ALL' or r['arm'] == arm) and (day == 'window' or r['day'] == day)]
            if sel:
                d, n = _share([r['grade'] for r in sel])
                app = [r['applicable'] for r in sel if isinstance(r['applicable'], int)]
                secs = [r['seconds'] for r in sel if isinstance(r['seconds'], (int, float))]
                rows.append((day, arm, len(sel), f'{d}/{n}', f'{100 * d / n:.0f}%' if n else '-',
                             sum(r['cut'] for r in sel), sum(r['cut'] and not r['marked'] for r in sel),
                             f'{statistics.median(app):g}' if app else '-', sum(r['xvx'] > 0 for r in sel),
                             f'{statistics.median(secs):.0f}' if secs else '-'))
    return rows


def _d_alerts(records: list[dict], days: list[str]) -> list[str]:
    alerts = []
    for arm in sorted({r['arm'] for r in records}) + ['ALL']:
        mine = [r for r in records if arm == 'ALL' or r['arm'] == arm]
        for day in days:
            start = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
            dk, dn = _share([r['grade'] for r in mine if r['day'] == day])
            bk, bn = _share([r['grade'] for r in mine if start <= r['day'] < day])
            if dn >= MIN_DAY and bn >= MIN_BASE and 100 * (dk / dn - bk / bn) >= D_JUMP_PP:
                alerts.append(f'ALERT {day} {arm}: D share {dk}/{dn} = {100 * dk / dn:.0f}% vs prior-7-day {bk}/{bn} = '
                              f'{100 * bk / bn:.0f}% (+{100 * (dk / dn - bk / bn):.0f} pp >= {D_JUMP_PP:.0f})')
    return alerts


def _alerts(records: list[dict], calls: dict, days: list[str]) -> list[str]:
    alerts = _d_alerts(records, days)
    for day in days:
        for arm in sorted({r['arm'] for r in records}):
            bare = sum(r['cut'] and not r['marked'] for r in records if r['day'] == day and r['arm'] == arm)
            if bare:
                alerts.append(f'ALERT {day} {arm}: {bare} cut review(s) (text_window.cap < body) without a partly-read marker')
    for (day, provider), stat in sorted(calls.items()):
        if day in days and stat['seconds'] and stat['runaway_s'] / stat['seconds'] > RUNAWAY_SHARE:
            alerts.append(f"ALERT {day} {provider}: runaway calls {stat['runaway_s']:.0f}s = "
                          f"{100 * stat['runaway_s'] / stat['seconds']:.0f}% of call seconds (> {100 * RUNAWAY_SHARE:.0f}%)")
    return alerts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, required=True, help='Selected Zotero Summarizer project (read only)')
    parser.add_argument('--days', type=int, default=14, help='Days shown, ending at the newest review/call day (default 14)')
    parser.add_argument('--strict', action='store_true',
                        help='Exit 1 if a stored review cut below the paper body has no partly-read marker (REQ-S6)')
    args = parser.parse_args()
    settings = Settings.load(project_root=args.project_root, load_env=False)
    try:
        stored = json.loads((settings.model_dir / 'deep_reviews.json').read_text(encoding='utf-8'))['reviews']
        providers = (yaml.safe_load(settings.config_path.read_text(encoding='utf-8')).get('llm_routing') or {}).get('providers') or []
    except (OSError, ValueError, KeyError, AttributeError) as exc:
        parser.exit(1, f'Could not read reviews/config: {exc}\n')
    records = [_record(r) for r in _dedup(stored).values()]
    calls = _call_stats(list(_read_journal(settings.model_journal_dir)), {p['name']: p['max_tokens'] for p in providers if 'max_tokens' in p})
    newest = max([r['day'] for r in records if r['day']] + [day for day, _ in calls] or [''])
    if not newest:
        parser.exit(1, 'No reviews found\n')
    days = [(date.fromisoformat(newest) - timedelta(days=i)).isoformat() for i in range(max(1, args.days) - 1, -1, -1)]
    shown = [r for r in records if r['day'] in days]
    print(f'Review quality, {days[0]} .. {days[-1]} (UTC; one review per paper, feed key preferred). '
          f"cut = text_window.cap < body; marker = text_window.note; X-vs-X = reviews with an identical-sides metric.")
    print(f"{'day':10} {'arm':14} {'reviews':>7} {'D/graded':>9} {'D%':>4} {'cut':>4} {'noMark':>6} {'covApp':>6} {'XvsX':>4} {'s/rev':>6}")
    for row in _arm_rows(shown, days):
        print(f'{row[0]:10} {row[1]:14} {row[2]:>7} {row[3]:>9} {row[4]:>4} {row[5]:>4} {row[6]:>6} {row[7]:>6} {row[8]:>4} {row[9]:>6}')
    keys = [r for r in stored.values() if (r.get('reviewed_at') or '')[:10] in days and _is_cut(r)]
    print(f"Stored review keys cut in window: {len(keys)} ({sum(not (r.get('text_window') or {}).get('note') for r in keys)} without marker; "
          'feed/native twins counted separately).')
    print('\nModel calls (journal, UTC day of call end):')
    print(f"{'day':10} {'provider':14} {'calls':>5} {'seconds':>8} {'runaway':>7} {'run_s':>7} {'run%':>5} {'numeric':>7} {'verifier':>8}")
    total: dict = defaultdict(lambda: defaultdict(float))
    for (day, provider), stat in sorted(calls.items()):
        if day in days and (stat['calls'] or stat['numeric'] or stat['verifier']):
            for name, value in stat.items():
                total[provider][name] += value
            print(f"{day:10} {provider:14} {stat['calls']:>5.0f} {stat['seconds']:>8.0f} {stat['runaway']:>7.0f} {stat['runaway_s']:>7.0f} "
                  f"{100 * stat['runaway_s'] / stat['seconds'] if stat['seconds'] else 0:>4.0f}% {stat['numeric']:>7.0f} {stat['verifier']:>8.0f}")
    for provider, stat in sorted(total.items()):
        print(f"{'window':10} {provider:14} {stat['calls']:>5.0f} {stat['seconds']:>8.0f} {stat['runaway']:>7.0f} {stat['runaway_s']:>7.0f} "
              f"{100 * stat['runaway_s'] / stat['seconds'] if stat['seconds'] else 0:>4.0f}% {stat['numeric']:>7.0f} {stat['verifier']:>8.0f}")
    print('(runaway = tokens_out > the provider\'s configured max_tokens; numeric = numeric_preflight rejections; verifier = other verifier rejections)')
    alerts = _alerts(records, calls, days)
    print('\n' + ('\n'.join(alerts) if alerts else 'No alerts.'))
    sys.stdout.flush()
    if args.strict and any('without a partly-read marker' in alert for alert in alerts):
        sys.exit(1)


if __name__ == '__main__':
    main()
