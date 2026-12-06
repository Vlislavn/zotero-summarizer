"""Analyzed Today: show only usable reviews (current, or outdated of the same PDF —
badged via ``review_freshness``) that pass ``recommendation``.

The browse tail starts with eligible analyzed overflow, then candidates with no
usable review. Only the first K analyzed papers take status/bulk slots. The
snapshot keeps one entry per normalized title (the best analyzed copy wins).

No roles, quotas, surprise picks or old-row filler: an empty slate is a valid
answer when nothing analyzed qualifies. Order: reading priority, independent
quality grade, the rank key, then newest. The default ranker ``goal_cos_v1``
(``_goal_rank``) keys on goal cosine and drops the quality-grade bonus.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from zotero_summarizer.runtime import today_ranker
from zotero_summarizer.services._common import normalized_title_key
from zotero_summarizer.services.model.rank_blend import quality_bonus
from zotero_summarizer.services.model.team_draft import TEAM_BOTH, team_draft_merge
from zotero_summarizer.services.triage.daily_select._allocation import _to_slate_paper
from zotero_summarizer.services.triage import today_exposure
from zotero_summarizer.services.triage.daily_select import _exploration
from zotero_summarizer.services.triage.daily_select._candidate import row_created_at
from zotero_summarizer.services.triage.daily_select._goal_rank import attach_goal_cos_keys
from zotero_summarizer.services.triage.daily_select._library_rank import attach_goal_library_keys, goal_library_keys
from zotero_summarizer.services.triage.daily_select._dataclasses import DailySlate
from zotero_summarizer.services.triage.daily_select._recommendation import recommendation, review_entry
from zotero_summarizer.settings import today_exploration_slots
from zotero_summarizer.today_ranker_modes import GOAL_COS, GOAL_LIB, INTERLEAVE

POLICY = "analyzed-today-v1"
UNREVIEWED_ROLE = "unreviewed"
# Shelf = "no review a reader can use": none at all, or one without readable source text.
# pdf_changed / source_unresolved reviews are stale for a changed PDF, not "unreviewed".
_SHELF_REASONS = frozenset({"no_current_review", "source_unavailable"})
_PRIORITY_ORDER = {"must_read": 0, "should_read": 1, "could_read": 2}


def _title_key(cand: dict[str, Any]) -> str:
    """Normalized title: one paper arrives under several feed keys (arXiv versions, cross-posted
    feeds, same-title series), so identity for display is the title, as in the Library queue."""
    return normalized_title_key(cand.get("title"))


def _first_per_title(cands: list, seen: set[str], title=_title_key) -> list:
    """Keep the first (best-ranked) entry per title; ``seen`` carries titles already shown."""
    out = []
    for cand in cands:
        key = title(cand)
        if key and key in seen:
            continue
        seen.add(key)
        out.append(cand)
    return out


def exploration_context(now: datetime | None) -> dict[str, Any]:
    """``build_analyzed_slate`` exploration arguments for the LOCAL day of ``now``."""
    day = (now or datetime.now(timezone.utc)).astimezone().date().isoformat()
    limit = today_exploration_slots()
    return {"day": day, "exploration_limit": limit,
            "explored": today_exposure.explored_today(day) if limit else {}}


def _draft_shelf(shelf: list[dict], candidates: list[dict], *, day: str, slate_id: str) -> tuple[list[dict], dict[int, str]]:
    """Draft the same title-deduped pending cohort in A and B order."""
    if not shelf:
        return shelf, {}
    scores = goal_library_keys(candidates, day)
    a = [cand["id"] for cand in shelf]
    if scores is None:
        return shelf, dict.fromkeys(a, "none")
    keys, has_library_score = scores
    by_id = dict(zip(a, shelf))
    b_key = {cand["id"]: key for cand, key in zip(candidates, keys)}
    b = sorted(a, key=lambda i: (-b_key[i], -row_created_at(by_id[i]).timestamp(), -i))
    if b == a:
        return shelf, dict.fromkeys(a, "none")

    # A missing score contributes zero, but other papers' scores can move its rank.
    missing = {cand["id"] for cand, known in zip(candidates, has_library_score) if not known}
    unchanged = {i for i, j in zip(a, b) if i == j and i in missing}
    # Reuse the saved-paper disclosure uniformly, without scores or a team hint.
    for cand in shelf:
        cand["selection_evidence"]["rank"].update(basis="goal_lib", key=None)
    picks = team_draft_merge(a, b, len(a), seed=f"{day}|{slate_id}", collapse_shared=False, mark_shared=True)
    teams = {p.item: TEAM_BOTH if p.team == TEAM_BOTH else "none" if p.item in unchanged else p.team.upper()
             for p in picks}
    return [by_id[p.item] for p in picks], teams


def build_analyzed_slate(
    candidates: list[dict[str, Any]], reviews: dict[str, Any], *, K: int, lookback_hours: int,
    day: str = "", exploration_limit: int = 0, explored: dict[int, str] | None = None, slate_id: str = "",
) -> DailySlate:
    """Up to ``K`` eligible candidates; ``pool_size`` counts every eligible one.
    ``exploration_limit`` > 0 adds marked below-the-bar cards (``_exploration``)."""
    ranker = today_ranker()
    goal_led = ranker in {GOAL_COS, GOAL_LIB, INTERLEAVE}  # no unmeasured quality bonus
    if goal_led:
        attach_goal_cos_keys(candidates)
    if ranker == GOAL_LIB:
        attach_goal_library_keys(candidates, day or datetime.now().astimezone().date().isoformat())
    ranked: list[tuple[tuple, dict[str, Any]]] = []
    below: dict[str, list[dict[str, Any]]] = {}
    shelf: list[dict[str, Any]] = []
    for cand in candidates:
        entry = review_entry(cand, reviews)
        cand["recommendation"] = decision = recommendation(entry)
        cand["review_freshness"] = (entry or {}).get("review_freshness")
        if entry is None or decision["reason"] in _SHELF_REASONS:
            shelf.append(cand)
        if not decision["eligible"]:
            pool = _exploration.pool_name(cand, entry)
            if pool:
                below.setdefault(pool, []).append(cand)
            continue
        quality = entry.get("quality") or {}
        key = (
            _PRIORITY_ORDER[decision["priority"]],
            0.0 if goal_led else -quality_bonus(quality.get("quality_band"), quality.get("grade"), use_band=False),
            -cand["rank_score"],
            -row_created_at(cand).timestamp(),
            -cand["id"],
        )
        ranked.append((key, cand))
    ranked.sort(key=lambda pair: pair[0])
    shown: set[str] = set()
    ranked = _first_per_title(ranked, shown, title=lambda pair: _title_key(pair[1]))
    papers = [_to_slate_paper(cand, role="model", selection=cand["selection_evidence"])
              for _, cand in ranked[:K]]
    if exploration_limit:
        picks = _exploration.choose(below, day=day, limit=exploration_limit, carried=explored or {})
        papers = _exploration.splice(papers, [
            _to_slate_paper(cand, role=_exploration.ROLE, selection=cand["selection_evidence"])
            for cand in picks], K=K, day=day)
    shelf.sort(key=lambda cand: (-cand["rank_score"], -row_created_at(cand).timestamp(), -cand["id"]))
    active = {paper.item_id for paper in papers}
    overflow = [_to_slate_paper(cand, role="model", selection=cand["selection_evidence"])
                for _, cand in ranked if cand["id"] not in active]
    shelf = _first_per_title(shelf, shown)
    visit_day = datetime.fromisoformat(day).date() if day else datetime.now().astimezone().date()
    teams = None
    if ranker == INTERLEAVE:
        shelf, teams = _draft_shelf(shelf, candidates, day=visit_day.isoformat(), slate_id=slate_id)
    unreviewed = [_to_slate_paper(cand, role=UNREVIEWED_ROLE, selection=cand["selection_evidence"])
                  for cand in shelf]
    ordered = [*papers, *overflow, *unreviewed]
    dates = {cand["id"]: row_created_at(cand).astimezone().date() for cand in candidates}
    position = {p.item_id: i for i, p in enumerate(ordered, 1)}

    def decorate(paper):
        return replace(paper, pool_position=position[paper.item_id], age_days=max(0, (visit_day - dates[paper.item_id]).days))

    hidden_quality = sum(cand["recommendation"]["reason"] == "quality_excluded" and cand["id"] not in active
                         for cand in candidates)
    funnel = {"pool_total": len(candidates), "earlier_days": sum(d < visit_day for d in dates.values()),
              "quality_excluded": hidden_quality, "displayable": len(ordered)}
    return DailySlate(papers=list(map(decorate, papers)), pool_size=len(ranked), lookback_hours=lookback_hours,
                      selection_policy=POLICY, unreviewed=list(map(decorate, unreviewed)),
                      overflow=list(map(decorate, overflow)), funnel=funnel, exposure_teams=teams)
