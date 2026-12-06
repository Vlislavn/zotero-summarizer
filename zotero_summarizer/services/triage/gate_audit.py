"""Blind Today projection and the weighted gate-loss estimate (A1)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from random import Random

from zotero_summarizer.domain import VERDICT_SOURCE_USER
from zotero_summarizer.services.golden import label_verdicts
from zotero_summarizer.services.triage.daily_select._candidate import _paper_url
from zotero_summarizer.storage import gate_audit as audit_store

SURFACE = "gate_audit"
STOPPING_RULE = "CI narrower than ±0.10 or R_upper < 0.8 (then move the gate threshold)."
_WANTED = {"must_read", "should_read"}
_MIN_RATED = 200


def today_draw(db_path: Path, now: datetime) -> dict:
    papers = [{"item_id": row["id"], "title": row["title"], "source": row["feed_name"],
               "abstract": row["abstract"], "link": _source_link(row), "user_priority": row["user_priority"]}
              for row in audit_store.today_draw(db_path, now)]
    return {"day": now.astimezone().date().isoformat(), "papers": papers}


def _source_link(row: dict) -> str:
    return _paper_url(row) or (row["guid"] if row["guid"].startswith(("https://", "http://")) else "")


def record_verdict(db_path: Path, item_id: int, priority: str, *, comment: str,
                   reasons_json: str | None, now: datetime) -> dict | None:
    result = audit_store.save_verdict(db_path, now.astimezone().date().isoformat(), item_id, priority,
                                     comment=comment, reasons_json=reasons_json)
    if result is None:
        return None
    label_id, key, model_priority, committed, reasons_saved = result
    if committed:
        label_verdicts.log_committed_transition(
            item_key=key, previous={}, new_user_priority=priority, model_priority=model_priority,
            source=VERDICT_SOURCE_USER, surface=SURFACE, comment=comment,
        )
    return {"id": label_id, "item_key": key, "reasons_saved": reasons_saved,
            "add_attempted": False, "add_status": "not_applicable", "added_to_library": False,
            "add_error": None, "zotero_key": None}


def _band_stats(day_bands: list[dict], bounds: tuple) -> tuple[dict, list[tuple[float, bool]]]:
    lo, hi, quota = bounds
    rated = [(1 / band["inclusion_probability"], draw["priority"] in _WANTED)
             for band in day_bands for draw in band["draws"] if draw["priority"] is not None]
    return {"score_min": lo, "score_max_exclusive": hi, "quota": quota,
            "population": sum(band["size"] for band in day_bands),
            "drawn": sum(len(band["draws"]) for band in day_bands),
            "audited": len(rated), "wanted": sum(wanted for _, wanted in rated)}, rated


def _wanted_total(strata: list[tuple[dict, list[tuple[float, bool]]]]) -> float:
    # With all draws rated this is exactly the sum of daily N/n-weighted hits.
    # With nonresponse, normalize the responding weights to the band total.
    return sum(stat["population"] * sum(w for w, hit in rated if hit) / sum(w for w, _ in rated)
               for stat, rated in strata if rated)


def _recall(kept: int, rejected: float) -> float | None:
    return kept / (kept + rejected) if kept + rejected else None


def _bootstrap(strata, kept: int) -> list[float]:
    rng = Random(7)
    estimates = []
    for _ in range(2000):
        resampled = [(stat, rng.choices(rated, k=len(rated))) for stat, rated in strata]
        estimates.append(_recall(kept, _wanted_total(resampled)))
    estimates.sort()
    return [estimates[50], estimates[1949]]


def estimate(days: list[dict], kept_priorities: list[str | None]) -> dict:
    """Estimate wanted papers in the sampled reject frame, not unscored/labelled rejects.

    Partial response assumes ratings are representative within each band after
    weighting. The percentile bootstrap is stratified by score band and holds
    observed kept labels fixed; neither missing kept labels nor exclusions are inferred.
    """
    strata = [_band_stats([day["bands"][i] for day in days], bounds)
              for i, bounds in enumerate(audit_store.BANDS)]
    counts = [stat for stat, _ in strata]
    n = sum(stat["audited"] for stat in counts)
    hits = sum(stat["wanted"] for stat in counts)
    population = sum(stat["population"] for stat in counts)
    kept = sum(priority in _WANTED for priority in kept_priorities)
    covered = population > 0 and all(rated or not stat["population"] for stat, rated in strata)
    rejected = _wanted_total(strata) if covered else None
    ci = _bootstrap(strata, kept) if covered and n >= _MIN_RATED and 0 < hits < n and kept else None
    # A degenerate empirical interval cannot establish the A1 stopping condition.
    if ci and ci[0] == ci[1]:
        ci = None
    recall = _recall(kept, rejected) if ci is not None else None
    return {"n_audited": n, "strata": counts, "days": len(days), "wanted_kept": kept,
            "kept_rated": sum(priority is not None for priority in kept_priorities),
            "kept_population": len(kept_priorities), "wanted_rejected_estimate": rejected,
            "reject_wanted_share": rejected / population if rejected is not None else None,
            "outside_bands": sum(day["outside_bands"] for day in days),
            "already_labelled_rejects": sum(day["already_labelled"] for day in days),
            "recall_kind": "labelled-kept proxy recall", "recall": recall,
            "recall_ci_95": ci, "provisional": ci is None, "min_rated_for_interval": _MIN_RATED,
            "stopping_rule": STOPPING_RULE}


def summary(db_path: Path) -> dict:
    return estimate(*audit_store.history(db_path))
