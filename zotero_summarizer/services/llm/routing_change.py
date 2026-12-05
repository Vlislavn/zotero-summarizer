"""A change of the deep-review route is never silent.

The route and its input budget decide how much of a paper the review reads, so a change
is logged once, appended to ``Settings.routing_change_log_path`` (when, old, new, source) and
shown as a notice on Today/Settings. The last log line is the "last recorded" route; the first
run only writes a baseline. Nothing here may break startup or a Settings save.
"""
from __future__ import annotations

import json
import os
import stat
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from zotero_summarizer.models import GoalsConfig
from zotero_summarizer.models.providers import resolve_stage
from zotero_summarizer.services._common import LOGGER, settings
from zotero_summarizer.services._io import now_iso

NOTICE_DAYS = 3  # how long the notice stays after a change


def _route(config: GoalsConfig) -> dict[str, Any]:
    from zotero_summarizer.services.library._paper_body import text_cap

    resolved = resolve_stage(config.llm_routing, "deep_review")
    lean = bool(resolved.provider.lean_deep_review)
    cap = text_cap(config.quality_review, resolved.provider, lean_tier=lean)
    return {"provider": resolved.provider.name, "model": resolved.model,
            "tier": "lean" if lean else "full", "window_chars": cap.chars, "whole_paper": cap.whole}


@contextmanager
def _log_open(mode: str):
    path = settings().routing_change_log_path
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND if mode == "a" else os.O_RDONLY
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(path.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        with os.fdopen(fd, mode, encoding="utf-8", errors="replace") as log:
            if not stat.S_ISREG(os.fstat(log.fileno()).st_mode):
                raise OSError("Routing log is not a regular file")
            yield log
    finally:
        os.close(directory)


def _valid_route(route: Any) -> bool:
    return isinstance(route, dict) and all(isinstance(route.get(k), str) for k in ("provider", "model", "tier"))


def _entries() -> list[dict[str, Any]]:
    entries = []
    try:
        with _log_open("r") as log:
            for line in log:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # a torn line must not hide the others
                if isinstance(row, dict) and _valid_route(row.get("new")):
                    if row.get("old") is None or _valid_route(row["old"]):
                        entries.append(row)
    except OSError:
        return []
    return entries


def _label(route: dict[str, Any] | None) -> str:
    return "none" if route is None else f"{route['provider']}/{route['model']} ({route['tier']} tier)"


def _consequence(route: dict[str, Any]) -> str:
    if route["tier"] == "lean":
        return (f"lean tier reads a {route['window_chars']:,}-char window; longer papers are only partly read "
                "(provider flag lean_deep_review); expect weaker reviews")
    return "full tier reviews the whole paper in the digest" if route.get("whole_paper") else f"full tier reads up to {route['window_chars']:,} chars of the paper"


def check(config: GoalsConfig, source: str) -> None:
    """Compare the deep-review route with the last recorded one; on a difference log + append."""
    try:
        new = _route(config)
        entries = _entries()
        old = entries[-1]["new"] if entries else None
        if old is not None and all(old.get(k) == v for k, v in new.items()):
            return
        entry = {"at": now_iso(), "old": old, "new": new, "source": source if old else "baseline"}
        path = settings().routing_change_log_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with _log_open("a") as log:
            log.write(json.dumps(entry, sort_keys=True) + "\n")
        if old:
            LOGGER.info("deep_review route changed (%s): %s -> %s; %s", source, _label(old), _label(new), _consequence(new))
    except Exception:  # noqa: BLE001 - observability must never block startup or a save
        LOGGER.warning("deep_review route change could not be recorded", exc_info=True)


def notice() -> str | None:
    """One plain sentence about the latest change (younger than NOTICE_DAYS), else None."""
    changes = [e for e in _entries() if e.get("old")]
    if not changes:
        return None
    for last in reversed(changes):
        if text := _notice(last):
            return text
    return None


def _notice(last: dict) -> str | None:
    try:
        at = datetime.fromisoformat(last["at"].replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - at > timedelta(days=NOTICE_DAYS):
            return None
        new = last["new"]
        head = f"Deep review now uses {new['model']} ({new['provider']}), changed {at.astimezone():%Y-%m-%d %H:%M}."
        if new["tier"] == "lean":
            return f"{head} This setup reads only part of long papers (about {new['window_chars']:,} characters), so reviews may be weaker."
        return f"{head} " + ("Its digest uses the whole paper." if new.get("whole_paper") else f"It reads up to {new['window_chars']:,} characters of each paper.")
    except (AttributeError, KeyError, ValueError, TypeError):
        return None
