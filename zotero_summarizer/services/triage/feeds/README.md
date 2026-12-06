# services/triage/feeds — the RSS daemon

Turns unread app-RSS items into scored `processed_feed_items` rows and an
advisory Today slate. Zotero Inbox materialization requires an explicit user
Add/positive verdict after review. The package is a facade (`__init__.py`);
each concern lives in a private sub-module.

Automatic brief rendering publishes presentation HTML, audit JSON and figures;
it does not create Markdown sidecars.

Daemon ticks refresh RSS and run Today preparation/render/cards/quality work on
each non-dry tick. The backlog drain refreshes only on its first tick and defers
the shared Today pass until its picker drains. `on_pick` can report the total
unread from the picker’s existing feed pools, without a count query; a saturated
pool makes the total unknown. The quality post-stage writes no labels in the
(default) `quality_gate.mode=mark`. In `hide` mode it can label eligible
materialized rows using the full-text rule or the abstract relevance floor;
`ZS_AUTO_QUALITY_GATE=0` still disables this tick automation. Neither setting
retracts any existing verdict.

Two reader roles per tick: the triage SOURCE is `AppRssReader` (the app-owned
`rss_feeds`/`rss_items` pool, refreshed in rotation each tick); Zotero-library
questions go through a separate OPTIONAL `ZoteroReader` (library dedup, outcome
membership, read-sync) — Zotero absent means those degrade to a logged skip.

```
run_daemon_loop ─every N s→ run_daemon_tick (_tick)
   refresh app RSS (rotating) → pick round-robin
     → dedup(identity → trashed-GUID → content → library[ZoteroReader]) → gate(_gate) ─reject──> recorded
                                  └─keep──> _triage (LLM score) ─> triaged_pending
   mark read (app rss_items; legacy Zotero rows via writer)
   read-sync: app-read guids → Zotero feedItems.readTime (_zotero_readsync — clears the unread badge)
   resolve due outcomes (_outcomes, ZoteroReader) → user_feedback
        once/day ▼
   run_daily_selection (_daily): rank top 1-2 (+black-swan), no Zotero Add
        → full-text refine → advisory picks
   explicit reviewed Add/positive verdict → Inbox → schedule outcome check
```

| file | responsibility |
|---|---|
| `__init__.py` | facade: re-exports the public + test-accessed API |
| `_common.py` | constants, `_generate_zotero_key` (alphabet from `integrations._zotero_write_common.ZOTERO_KEY_ALPHABET`), `TriagedCandidate`/`DaemonTickReport`, conn + config helpers (leaf) |
| `_triage.py` | abstract-only triage primitive + concurrent scoring + prestige re-score — incl. the cold-start author prior via `cold_start_policy_from_config` (an unknown author h-index stays `None`, including telemetry, and never becomes UI evidence); exact HackerNoon hosts select the practitioner prompt while retaining the common result/scoring path (accepts a `triage_llm` override — the backlog drain passes the optional `CUSTOM_*` provider) |
| `_gate.py` | (gate-only rejects and near-threshold rejects now carry plain sentences instead of raw scores) Phase 1.13 classifier gate, counterfactual audit, background retrain. In `gate_only` mode an item the gate cannot score (still no title+abstract after the OpenAlex backfill in `model.predict`) has no LLM fallback, so it is returned as a terminal gate-reject `(item, None)` instead of a predictionless survivor — `record_tick_decisions` records it `gate_rejected:gate_unscorable:no_abstract` and marks it read, so one no-abstract item no longer crashes the whole drain. `install_gate()` is the **single source of truth** for "a fresh gate is live": atomic swap + immediate Today-slate rescore — both the daemon retrain (`_gate_retrain_worker`) and the UI `POST /api/admin/retrain` install through it, so the in-memory gate and the slate never drift from the on-disk artifact. `schedule_slate_rescore_async()` re-scores on a background thread (used at startup when a cached gate loads with an unchanged sha → no retrain fires). `install_gate` clears `RuntimeState.classifier_gate_error` on success and the retrain worker records it on failure, so the readiness probe reports WHY the gate is `None`. The background `_gate_retrain_worker` now threads `triage_db_path` into `train_and_save`, so the daemon retrain applies the SAME `hybrid_gt` verdict/outcome overlay as `/admin/retrain` (without it it trained on raw-CSV labels, missing user verdicts + the unchecked-add downgrade) |
| `_daily.py` | advisory plateau selection: candidate scoring, black-swan allocation and full-text refine only; no automatic write, cutoff or rejection |
| `_daily_materialize.py` | legacy daily write helper, now guarded by explicit approval plus current review before any key reservation:  restores the exact persisted summary after restarts (logged refined/persisted/legacy source plus shared rendered/HTML character counts, words, sections and actual generic headline fallback), commits a stable per-row key reservation, then writes Inbox + note + tags and flips the decision only on first materialization; legacy rows retain the sparse fallback. Returns the persisted key directly; failures propagate to the run boundary. The shared writer is backup-first, refuses while Zotero runs and treats a committed key as a whole-operation no-op on retry; outcome timing and later user changes survive retries |
| `_tick.py` | the thin daemon-tick orchestrator — sequences triage, read sync and Today post-stages. `_auto_prepare_today` and the opt-in evidence worker are separate background runs (see `services/triage/README.md`); both the daemon and backlog use `run_today_post_stages`. Undecided rows remain pending rather than being auto-rejected when the top picks change. `_resolve_tick_flags` derives the per-tick dedup/mark-read/outcome config; the tick accumulates counters directly in `DaemonTickReport` and logs its serialized result. Preparation and render consume only the current versioned deep-review contract, so a prompt/policy upgrade refreshes stale cache entries instead of silently automating from them. The render step resolves each feed key through the key-aware reader (`resolve_reader_for_key`) and does not retry a brief whose last build failed less than six hours ago (a bot-challenge page used to be re-acquired every tick). The render assembly passes an explicit `quality_first=rank_quality_first_enabled()` — a daemon-internal merge writing `interleave_log` would claim the day with attribution the user never saw |
| `_tick_setup.py` | `resolve_tick_adapters` — the per-tick reader/writer/zotero-reader resolution phase (app-RSS source reader vs the OPTIONAL Zotero read/write adapters, each degrading loudly when Zotero is absent) |
| `_tick_phases.py` | the tick's non-dedup phases: round-robin pick, dedup-prep + **identity dedup** (`prepare_unprocessed`, same `feed_item_id`), triage stage, record decisions, mark-read + `_TickResults`. Auto-resolved feeds are filtered by `feeds.exclude_feeds` (non-paper feed NAMES, e.g. GitHub releases — never scored/materialised) |
| `_rescue.py` · `_rescue_l1.py` | shared full-text acquire/re-score primitive + gate-reject and G10 L1-hide rescue policies. Keeping the primitive outside `_tick_phases` removes the old reverse import from rescue policy back into orchestration |
| `_tick_dedup.py` | the tick's **content/trash dedup** phases (split out of `_tick_phases` for file-size + single responsibility). `dedup_against_processed` runs two guards, both recorded `rejected_dedup_processed` (no LLM call, never returns to Today): **trashed-GUID suppression** (always on — drops any re-arrival whose stable GUID matches a paper the user threw away via `user_rejected` / Zotero `trashed`/`deleted_all`; catches id-less items DOI/arXiv can't, and re-arrivals under a fresh `feed_item_id`) and **content dedup** (DOI/arXiv vs `processed_feed_items`, gated by `feeds.dedup_against_processed`, default = the library-dedup flag). `dedup_against_library` normalises DOIs (URL/prefix variants) and skips an item on a lookup error (never re-materialises a dupe) |
| `_outcomes.py` | outcome detection: Zotero membership → outcome; `storage.feeds.record_outcome` stages the first resolution and matching training signal in one transaction, using the shared outcome weights/relevance mapping. Read/write failures propagate and remain retryable; concurrent stale snapshots cannot resolve twice. After commit, appends `outcome_resolved` to the interaction log (keyed by `feed_item_id`); that JSONL append remains a separate effect, not part of the SQLite transaction |
| `_zotero_readsync.py` | the read-sync reconciler: sweep Zotero's unread `feedItems`, mark read every guid the app already read (`rss_items.read_at`). This is what clears Zotero's unread badge since the app-RSS migration (step 5 only writes the app DB); also picks up user actions (Today Trash) one tick later. Gated by `feeds.zotero_read_sync` (default on) + not dry_run/review_mode; Zotero absent or DB-locked → logged skip, self-heals next tick |
| `_loop.py` | the long-running asyncio loop driving `run_daemon_tick` |

**Boundaries:** imports `model/` (gate, prestige, surprise), `zotero/` (pending),
and `storage.feeds`; standard services rules. `_common` is the leaf — siblings
import from it, never the reverse.

`_tick_phases.mark_processed_read` collects IDs before writing. App RSS read
state and its processed-row markers commit together, before the legacy Zotero
path runs. Zotero uses the writer's backup-first lock retry; only a normal
return (even zero updated rows) triggers a separate marker commit. An unavailable
writer or a writer exception is logged and skips that commit, with no tick-level
retry of the batch. App storage failures still propagate.

Optional Zotero read-sync logs backup/retention filesystem failures and returns
zero without interrupting the tick or replaying the batch. Markers may already be
committed; the next tick rescans unread rows rather than assuming rollback.

App-RSS refresh errors propagate out of the tick: the reader records the failing
feed and rolls back that feed's item writes before raising. A failed refresh
cannot silently continue into triage against a stale source pool.

The retrain worker writes to `Settings.model_dir`; full-text refinement passes
`Settings.pdf_cache_dir` to the PDF integration. Both are project-local data paths.

Startup/per-tick retrain scheduling shares `model.classifier_inputs` with the
cached loader: verdict-only, config, tuning, code and corpus changes can retrain
without a CSV edit. Legacy models lacking input identity are stale. The worker
uses the currently configured classifier name, not the predecessor's name.
The existing live gate remains available while background retraining runs.
With `ZS_AUTOMATIC_GATE_UPDATES=0`, the scheduler returns before inspecting
training inputs or starting a worker. This covers per-tick retraining as well as
startup; lifecycle separately suppresses its cached-gate rescore fallback.
Explicit training/install/rescore and goal-change commands remain unchanged.
Startup and gate installation share the same quality formatter. An undefined
Spearman (`None`) logs as `quality=n/a`; measured zero remains `Spearman=0.000`.

Gate installation and Today rescoring happen in sequence, not one transaction.
A rescore error propagates to both UI and daemon callers; the new live gate is
not rolled back. Startup's rescore thread likewise reports uncaught failures.
There is no successful `None` result on error (`None` means an explicitly skipped
rescore only), and retrain failures are recorded without claiming the old gate
was necessarily retained.

Each tick owns a nonblocking SQLite exclusive lock in a separate
`<triage-db-stem>.tick-lock.sqlite` beside the Settings-provided triage database.
It covers pick/dedup/LLM/persistence and the daemon's per-tick Today work; the
UI drain's deferred Today pass runs after the locked ticks.
A competing tick fails before selecting items. SQLite releases it on exceptions or
process exit; there is no PID check, stale-file deletion or new locking dependency.
The lock database contains no app rows and does not block normal triage-DB writes.
This is one tick per store, not a distributed per-item lease.

The picker uses one reader call per feed in both modes: None is explicitly
unlimited end-to-end, and bounded mode interleaves with itertools without pop(0).
Reader failures propagate. Dry ticks do not refresh RSS, clear retryable errors,
schedule retraining, record decisions, mark read, resolve outcomes or start
automatic review/render work. Existing model/input caches may be read or warmed.
Tick counts are accumulated in DaemonTickReport itself; dataclass serialization
includes `fatal_llm_error` and counts recognized `shim_refusals` within `errors`.
The worker uses the HTTP status and structured error code, not message text:
429 `shim_budget` / `queue_full`; 503 `pi_unavailable` / `shim_unavailable`
or launcher/route readiness codes (`pi_missing`, `pi_destination_unverified`,
`pi_auth_unverified`, `pi_route_unverified`, `route_account_changed`). The tick
logs one `shim unavailable: <code>` warning and leaves refused items unread for
retry. If these are the only errors, `feeds serve` waits the regular
`daemon_tick_seconds` before its next tick, without retrying within the tick.
Other failed reports and exceptions still stop the loop, which removes its
signal handlers on exit; zero ticks does no work.

Weekly Feedback runs only when explicitly enabled for `feeds serve`. Owned
SIGINT/SIGTERM during analysis drain the child and stop the daemon cleanly
without starting a feed tick or advancing the cursor. Other failures propagate.

The existing daemon training-ledger producer is retained with its original synthetic-trainer regression suite. It appends retained artifact identities only after install/rescore; this packaging adds no fitting, inference or new identity authority.

Retain original RSS partition consumption of the producer-owned private prefilter outcome, not generated tags.

The existing question/native source stack carries the original post-commit materialization/verdict/recovery mirror callers. No new delivery controller or source-derived action is designed here.

`_triage` sizes its pool with `services/llm/concurrency.effective_llm_concurrency`; `_tick` reads `services/model/quality_flags.rank_quality_first_enabled`.
