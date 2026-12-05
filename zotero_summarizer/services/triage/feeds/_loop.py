"""feeds: the long-running asyncio daemon loop driving `run_daemon_tick`."""
from __future__ import annotations

import asyncio
import signal
import sys
import time
from typing import Any
from datetime import datetime, timezone

from zotero_summarizer.services.golden.feedback_analysis import weekly_switch
from zotero_summarizer.settings import Settings

from zotero_summarizer.integrations.zotero_read import ZoteroReader
from zotero_summarizer.integrations.zotero_write import ZoteroWriter
from zotero_summarizer.services.triage.feeds._common import LOGGER, _load_config
from zotero_summarizer.services.triage.feeds._tick import run_daemon_tick


async def run_daemon_loop(
    *,
    reader: ZoteroReader | None = None,
    writer: ZoteroWriter | None = None,
    feed_library_ids: list[int] | None = None,
    max_ticks: int | None = None,
    feedback_settings: Settings | None = None,
) -> None:
    """Long-running daemon: tick every N seconds until shutdown.

    SIGINT / SIGTERM finish the current tick (in flight) and then exit
    cleanly — no half-applied state because each tick's DB writes are
    committed before sleeping.

    `max_ticks=None` runs forever; set a finite value for testing.
    """
    if max_ticks is not None and max_ticks < 0:
        raise ValueError("max_ticks must be nonnegative")
    if max_ticks == 0:
        return
    config = _load_config()
    feeds_cfg = config["feeds"]
    tick_seconds = int(feeds_cfg.get("daemon_tick_seconds") or 300)
    daemon_batch = int(feeds_cfg.get("daemon_batch_size") or 5)
    LOGGER.info("daemon starting tick_interval=%ds batch=%d", tick_seconds, daemon_batch)

    stop_event = asyncio.Event()

    def _on_signal(*_args: Any) -> None:
        LOGGER.info("daemon received shutdown signal — finishing current tick")
        stop_event.set()

    loop = asyncio.get_running_loop()
    registered = []
    tick_count = 0
    feedback_retry_at = 0.0  # monotonic; a failed weekly analysis is retried hourly, never every tick
    try:
        if sys.platform != "win32":
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, _on_signal)
                registered.append(sig)
        while not stop_event.is_set():
            if (feedback_settings is not None and feedback_settings.feedback_schedule_enabled
                    and weekly_switch.is_enabled(feedback_settings) and time.monotonic() >= feedback_retry_at):
                from zotero_summarizer.services.golden.feedback_analysis.scheduler import run_due_feedback
                try:
                    feedback = await run_due_feedback(feedback_settings, now=datetime.now(timezone.utc))
                except (InterruptedError, KeyboardInterrupt) as exc:
                    if getattr(exc, "feedback_signal", None) not in (signal.SIGINT, signal.SIGTERM):
                        raise
                    _on_signal()
                    break
                except Exception:  # the analysis is optional: it must never stop feed ingestion
                    LOGGER.exception("weekly feedback analysis failed; retrying in 1h")
                    feedback_retry_at = time.monotonic() + 3600
                    feedback = {"status": "failure"}
                LOGGER.info("weekly feedback: %s", feedback)
                if stop_event.is_set():
                    break
            report = await asyncio.to_thread(
                run_daemon_tick, reader=reader, writer=writer,
                feed_library_ids=feed_library_ids, batch_size=daemon_batch,
            )
            tick_count += 1
            LOGGER.info("tick %d: %s", tick_count, report.as_dict())
            if report.fatal_llm_error or (report.errors and report.errors > report.shim_refusals):
                raise RuntimeError(f"Feed tick {report.tick_id} failed: errors={report.errors}, fatal_llm_error={report.fatal_llm_error}")
            if max_ticks is not None and tick_count >= max_ticks:
                break
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=tick_seconds)
            except asyncio.TimeoutError:
                continue
    finally:
        for sig in registered:
            loop.remove_signal_handler(sig)
    LOGGER.info("daemon exiting after %d ticks", tick_count)
