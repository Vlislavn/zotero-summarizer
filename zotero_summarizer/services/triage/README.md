# services/triage — the RSS daemon pipeline

`daily_members.read_members` reads up to20 requested PKs, including old, handled
and unavailable rows, without ranking, inference, attribution or writes. It uses
current verdict precedence, sibling materialization/pending state and bounded
read-only review projection. Note-delivery snapshots expose revision/target/pending,
not note bodies; one `alias_resolver` per request serves all members (a per-member rescan of the feed history made 12 ids take ~1.8 s). Browser membership is not a daemon queue or write authorization.

`today_exposure` is the owner-approved, local-only record of Today exposure in
`Settings.today_exposure_log_dir` (`data/today-exposure/<local day>.jsonl`, `run_log` NDJSON,
envelope `ts/event/schema(2)/git_commit/ranker` — the same startup ranker id used by [Today selection](daily_select/README.md)): `today_slate` (one per `GET /api/daily`:
`slate_id` — adopted as the browser visit id —, local `day`, policy, `gate_sha`,
`goals_hash`, `k`, `pool_size`, the ordered pool snapshot (active, overflow, pending) with role, `exploration`
+ `pool`, priority/reason and scores), `today_event` (browser `card_shown`,
`card_dwell`, `open_review`, `open_link`; `POST /api/daily/events`) and `note_saved`
(length only). It is a separate file because the feedback-analysis reader treats every
interaction-log line as a decision; Add/Trash/verdicts stay in the interaction log and
join by `item_key` + `ts`. Ids, scores, enums and durations only. `ZS_TODAY_EXPOSURE_LOG=0`
writes nothing and disables exploration (the per-day limit is counted from this log).
`interleave_v1` adds `team` only to `today_slate.members`: `A`/`B` for credited
pending picks, `both` for shared picks or undrafted cards, and `none` for uncredited
pending cards. Join actual `card_shown` events by `(slate_id, item_id)`; the browser
never sends or sees the team.
`explored_today(day)` reads back the exploration items already shown that local day
(only that day's file). Write failures are logged and dropped; malformed lines are skipped.

`gate_audit` is a separate blind spot-check. The first draw can use the prior
seven days; later draws use newly processed rows within seven days, enrolling
stable feed keys once so the estimates do not count overlapping windows twice.
Quotas are 5/3/2 for descending score bands; short strata are not filled from
other bands. The summary weights rated rejects by inverse draw probability,
reports out-of-band and already-labelled rejects separately, and shows explicit
kept-label coverage. The labelled-kept proxy recall holds the observed kept
count fixed; its stratified bootstrap is approximate and assumes representative
responses within bands. The API withholds the recall and interval before 200
ratings, with zero observed wanted rejects, or when the interval is degenerate. Neither unlabelled kept papers nor
uncovered rejects are inferred. This does not change the gate or shortlist.

`today_preparation` keeps up to 20 eligible-or-pending candidates analyzed ahead
of Today. `plan` starts with the first 15 cards of the last default-window Today
response in this process, or a fresh analyzed slate from `assemble_daily_slate`
if there is no such visit. The top 60 in control order follow, without duplicates
(168 h, existing trash/handled/dedup guards). The plan reuses every current result,
including negative and `needs_pdf` results, and queues missing or outdated reviews. `start` runs one background thread per process (`_flight.FlightLatch`), one
paper at a time: headless acquisition (`allow_headed_fallback=False`; browser only
when `university_access.headless`), then the existing `deep_review` worker (started `background=True`: it queues behind any review the owner asks for and never takes the last pool slot) with a
`pdf_overrides` path (`AcquireResult.as_override()`), or a `needs_pdf` placeholder when nothing (or only a web page)
was found. Preparation skips matching deterministic source rejections during the
configured cooldown, across runs and restarts. Other failures remain eligible;
the last run's diagnostics are kept in process only for status and batch Retry.
Preparation runs in whichever process ticks (the API's triage button or `feeds serve`);
a one-shot `feeds tick` exits after at most the paper in flight. `status` derives
`ready`/`left` from current reviews only, like the worker. Outdated usable reviews
can still display on Today but are not `ready` here. Cooling-down keys are excluded
from `left`; failures are reported across the priority slice and control top 60. `failure_status` supplies the backlog poll with `running`,
`failed`, `reason`, `provider`, `progress`, and the active `review_failures` map
for feed cards without reading the plan or review cache. Both Today reads include
`preparation.review_activity`: positions of waiting feed jobs, total waiting jobs
(both lanes, excluding jobs with a slot), and feed worker start times. These are
process-local observations, not the preparation plan or queue state of another process. The worker snapshots the current paper's position, title, start time
and mean duration of completed attempts in this run. The poll reads the step label
from the existing in-memory deep-review status; no current paper means null progress. Provider
errors reuse the deep-review recovery text and configured model/host, including
metadata for the saved fallback if set, never raw job errors. Explicit retry uses
the same latch and run limit and considers only this process's previously failed
keys, not unattempted or newly outdated papers. Ranking only orders the work; `daily_select`
decides what Today shows. One `GET /api/daily` runs inside `runtime.request_memo`:
review currentness (`deep_review.current_reviews`) and the filtered unhandled pool
are computed once and shared by the slate, `status` and the header count.

`today_evidence.py` walks the analyzed slate's visible order, including both tails,
independently of preparation. A process latch and DB-scoped file lock keep one
serial worker across HTTP and daemon triggers. The cache-only batch uses stable
feed keys and the same triage DB; it does not rank or log a new visit. Today evidence
responses add `asked` to model facts, even from older cache rows, without a cache write
or recheck. The worker applies literal PDF rules, then Jev when hosted consent and
public-source checks pass (or `evidence_pass.allow_non_public_sources` is on). If configured for the loopback `pi-shim`, the feed stage
gets one fallback request for unresolved items within the paper deadline: Jev’s
candidate passages and neighbors, or the capped reference-stripped body if Jev
settles nothing. `unavailable` can mean the hosted check could not finish even
when local facts were saved; `coverage` still reports whether PDF text was read.
The worker reserves
paper attempts before acquisition and spend before each ask/confirmation; a spent
or uncertain submission is not silently retried for the same feed revision.
A later trigger can resume a capped tail. No review, grade, Add or label writes.

Daily selection now ranks candidates without putting them into Zotero.
`daily_actions` resolves its target collection with `services.zotero.collections.resolve_collection_name` (unknown key → 400 `invalid_collection`) and checks current full-text review eligibility before any Add
label/pending state/write; mixed batches report blocked rows as
`code=review_required` while eligible rows proceed. An explicit positive feed
verdict follows the same gate. Pending Add is committed only while the
SQLite-locked current verdict remains positive; a newer Trash produces a
`superseded` per-item result instead of reviving a rejected paper. Trash and negative verdicts work without review.

Turns raw RSS feed items into scored, ranked `processed_feed_items` rows that
the Today tab consumes. The cheap `model/` gate fast-rejects; survivors get an
LLM summary + composite score. Summarization and the legacy LLM backlog drain
resolve clients through `services.llm.factory` with the existing runtime cache;
the default ML-only drain never resolves a client. `summarization.py` applies the corpus-affinity fast-reject through one
`_corpus_fast_reject` gate shared by the abstract and full-text pipelines.

```
Zotero feedItems ─feeds.run_daemon_tick→ gate(model) ─reject──> dropped
                                            │              └─rescue──> scored row
                                            └─keep──> summarization (LLM) ─score→ row
   recover_abstractless   : acquire-before-score rescue (see below)
   select.plateau_select  : daemon's materialization cutoff (kneedle elbow)
   today_preparation      : analyze top-ranked feed papers ahead of Today (background)
   daily_select/          : Today's slate (analyzed policy for /api/daily; legacy roles)
   daily_actions          : Today "Add to library" / "Trash" (write labels)
   triage_jobs            : on-demand library triage jobs
   triage_backlog         : drain the un-triaged backlog — ML-only by default
```

**ML-first drain (default).** The "Triage backlog" button runs the gate ONLY
(`gate_only=True`, `bulk_drain_gate_only` config): the classifier scores every
survivor from embeddings + prestige with **no per-item LLM call** — fast,
memory-safe, GPU-accelerated. Rows are written `triaged_pending` + marked read
(`review_mode=False`). This scoring phase does not perform full-text analysis;
the separate bounded `today_preparation` pass can start after a daemon tick or
once after a drain only when `quality_review.auto_on_tick_k > 0`, and once ~30 s after server startup (`today_preparation.schedule_on_startup`,
because `serve` runs no tick loop). Startup can exceed the normal per-run cap only
to finish the eligible first 15 before the two library prewarms launch. If the latch
is still busy after 30 s, the active run is left alone and prewarms are released.
Explicit per-paper Deep Review remains available.
**Fail-fast precondition:** the gate-only drain MANDATORILY needs a live
classifier gate, so the `POST /api/daily/triage-backlog` route calls
`services.readiness.require("classifier_gate")` first — a missing gate (e.g.
`lightgbm` uninstalled, or a retrain still in flight) returns a `503` with the real
reason instead of starting a doomed background spin that re-fetches the same batch
forever (the 2026-06-16 bug). `_drain_worker` repeats the check as defence-in-depth
and its exception boundary now `LOGGER.exception`s, so a drain failure is never
swallowed unlogged again. `triage_backlog.status()` exposes `gate_reject_rate`,
`gate_onward`, current phase, step, elapsed whole seconds and completed scoring
decisions. `queued` is the first pick's unread
snapshot (null if any feed query hit its cap); duplicates, unscorable rows and failed
attempts can make `scored` lower than that snapshot. A drain refreshes RSS only on
its first batch, runs Today work once after scoring (even with no unread, since it
can work on existing papers), and skips the slate rescore only if it added no
pending rows and the same project and gate SHA have a successful default rescore
in this process. Manual and gate-install rescores still run unconditionally.
Concurrency for the remaining LLM work (legacy drain / live daemon) is provider-aware: **1 for a
local model**, the configured `TRIAGE_JOB_CONCURRENCY` for a remote one
(`services.llm.concurrency.effective_llm_concurrency`).
A recognized shim refusal stops the legacy LLM drain after the current tick.
Refused items stay unread and job status shows `shim unavailable: <code>`
unless an existing fatal endpoint/auth error took precedence. Rerun when the
shim is ready. The ML-only drain and other error handling are unchanged.

**Acquire-before-score rescue (`recover_abstractless_rescues`, `feeds/_rescue`).**
Prestige-journal RSS (Nature/Science/Cell/NEJM/Annals) ships only a boilerplate
publication notice — not a real abstract — so the gate's abstract-derived features
(`abstract_log_len`, `semantic_match_specter2`) score the paper on no content and
drop it to `dont_read` (the 2026-06-23 "Conversational AI for Disease Management"
miss: gate 0.299, yet goal_sim 0.556). Right after the gate, for each *rejected*
item that (a) has **no usable abstract** (`_common._has_usable_abstract` strips the
notice + title; `< min_abstract_chars` of prose left) **and** (b) whose strongest
research-goal cosine — already computed by the gate, read from
`pred.aux_context["goal_sims"]` for free — clears `recover_abstract.goal_sim_threshold`,
it fetches the full text via the review-fleet chain (`library/_pdf_acquire`) and
re-scores on the PDF (`run_pipeline` + `_apply_prestige`), injecting a finished
`TriagedCandidate` into the triaged bucket. `max_per_tick` caps the browser/paywall
fetch so it never runs across a whole journal backlog (the cap is logged). Any
per-item fetch/score failure leaves the gate verdict standing (mirrors
`_daily._maybe_full_text_refine`). Disabled (`enabled=False`) → the gate verdict is
final, as before. Skipped in `gate_only` mode (no LLM).

| file | responsibility |
|---|---|
| `feeds/` | the daemon orchestrator package — facade re-exports the sub-modules below |
| `feeds/_common.py` | constants, the tick-report dataclass, low-level helpers (leaf) |
| `feeds/_triage.py` · `feeds/_gate.py` | abstract triage + concurrent scoring + prestige · classifier gate + audit + retrain. Review payloads carry `summary_schema_version=1`, so delayed materialization after restart reconstructs the full note and rejects future contracts. |
| `feeds/_daily.py` · `feeds/_tick.py` | daily plateau selection + refine · one daemon tick (orchestration). After triage the tick starts Today preparation (`_auto_prepare_today` → `today_preparation`, gated by `quality_review.auto_on_tick_k` = papers per run, 0 = off; no Zotero write). A third step `_auto_render_slate` (gated by `quality_review.render_on_tick_k`, default 3) then builds the paper brief (presentation HTML/audit JSON/figures, no Markdown sidecar) for the TOP-K feed papers — only keys ALREADY reviewed and still current — via `paper_render.start_build`. So a top feed paper opens with the same brief as a library item (`/paper/:stable_feed_key`). On "Add to library", `daily_actions._carry_renders_best_effort` rebuilds the render under the new Zotero key |
| `feeds/_tick_phases.py` · `feeds/_rescue.py` | discrete tick phases, with read-ID collection separate from each source’s mark-and-record path · capped acquire-before-score policies and shared fetch/re-score primitive |
| `feeds/_outcomes.py` · `feeds/_loop.py` | outcome detection → feedback · the long-running asyncio loop. `_outcomes` also appends an `outcome_resolved` event to the agentic interaction log (`services.interaction_log.log_behavioural_outcome`) — the daemon-resolved 7-day engaged/moved/trashed signal, joined to the at-triage verdict by `feed_item_id`; this is the second event producer (daemon thread, shared UTC stamp) |
| `summarization.py` | LLM summarize/refine pipeline, including optional exact-URL `method_and_code`; `run_abstract_dry` reuses its real prompt/scoring path for Doctor but omits corpus context and writes |
| `_method_admission.py` · `_method_context.py` | exact complete original-source URI admission and local rejection receipts · bounded, escaped whole original URI windows for long-source generation; neither classifies scientific support or contribution relevance |
| `prompts.py` | security-directed code defaults; HackerNoon gets the practitioner rubric through the same triage contract; legacy refinement cannot recommend deep/full reading from absent/short full text; `DEFAULT_MAP_PROMPT` serves map-reduce deep review |
| `select.py` | plateau/elbow cutoff for daily materialization |
| `daily_actions.py` | Today keep/trash → Zotero + training labels. "Add" files into the user-chosen collection (`add_to_library(item_ids, target_collection_key=None)` resolves the picker's key → name via `ZoteroReader.collection_name_for_key`, an unknown key → 400; default None → "Inbox") and writes a PROVISIONAL verdict (`label_verdicts.source='machine_add'`, tier `feed_interest`) — captured as interest but UNCHECKED, so `golden/hybrid_gt` caps its effective training label at weak `could_read` (not the `should_read` shown for display intent) until you verify it or the 7-day materialization outcome resolves; trash stays a deliberate `user` verdict and flows through `golden.label_verdicts`, which preserves its prior→new transition and prevents a later machine-add retry from overwriting it. After a usable cached review, an explicit positive verdict (must/should/could) on a feed paper materializes it into the Inbox — `materialize_feed_verdict(item_key, user_priority, create_if_missing=True)` reuses the same `_materialize_one`/`_mark_pending` core as `add_to_library` but writes NO training label (the verdict is already saved), instead stamping `user_priority` as the new item's ground-truth `label:<priority>` tag in the same write so it reaches Zotero even while Zotero stays open (the standalone `zotero_set_label_tag` refuses to). With `create_if_missing=False`, it resolves an already-materialized target for a negative verdict/comment without creating a rejected paper; `dont_read` never adds. On "Add", an IN-PLACE Today review (cached under `stable_feed_key`) is copied onto the new library `item_key` (`deep_review.copy_review`) so the deep review persists into the library. Both keep (`today_keep`) and trash (`today_trash`) also append a `human_feedback` event to the agentic interaction log via `_record_label` (`services.interaction_log.log_feed_decision`) — the gate's pre-mutation derived priority + the human's keep/trash. The daemon gate retrain (`feeds/_gate`) threads `triage_db_path` into `load_or_train`, so it applies this overlay too (not just `/admin/retrain`). **Trash marks the feed items read best-effort**: the `dont_read` labels are the source of truth and are committed per-row, so a Zotero-DB-lock on `mark_feed_items_read` reports `marked_read: 0` + `marked_read_error` instead of 500-ing the whole batch after the labels already saved (matches the per-row best-effort contract) After the Add commits, the open-access PDF is attached through `library.fulltext.attach_best_effort` (shared with Search Add; never fails the Add). |
| `triage_jobs.py` | owns on-demand triage workers and their item task groups; cancellation is `cancelling` until blocking work drains, then `cancelled`; job snapshots and cancellation/start writes serialize under the existing start lock |
| `_plain_error.py` | plain text for a failed job item / drain run: timeouts → «The model did not answer in time; try again.», sqlite busy → «The database was busy; run again.», otherwise the exception's own text |
| `_execution.py` | context-preserving blocking calls that retain thread ownership on timeout/task cancellation, plus cooperative pipeline stop checks; a deadline stops subsequent work and drains the current call before releasing the slot |
| `triage_backlog.py` | single-thread **ML-only** drain of un-triaged feed backlog (gate scores; no LLM); the UI button never auto-materialises into the Inbox; `status()` surfaces `gate_reject_rate`. On completion it **auto-rescores the slate** (`rescored`/`rescore_error` in `status()`) so freshly-drained rows rank consistently with what was already there |
| `rescore_slate.py` | re-score the CURRENT Today slate in place with the live gate; rewrites only the gate-derived fields via `storage.feeds.update_scores` — never a card's decision/read-status, and skips already-handled rows so nothing is re-surfaced. It is now triggered **automatically** (not just by `POST /api/daily/rescore-slate`): after a backlog drain, after any gate retrain (daemon or UI `install_gate`), and at startup for a cached gate — so new Today selections reflect the current model; retained shortlist scores/reasons remain selection-time observations |
| `daily_select/` | the role-allocated Today slate (see its README) |

**Source: the app-owned RSS pool.** Since the app-RSS migration the daemon's
default reader is `integrations/app_rss.py` (`AppRssReader`): subscriptions live
in the app's `rss_feeds` table (seed via Settings or `POST /api/rss/import-zotero`),
and each tick fetches upstream RSS/Atom directly into `rss_items` — rotating
least-recently-fetched-first so a bounded pass covers EVERY enabled feed; nothing is cut before dedupe (arXiv queries are paged to the watermark/`feeds.backfill_days`), while LLM work stays bounded by `daemon_batch_size` per tick. The
pipeline stays source-agnostic (any public RSS/Atom URL: arXiv, bioRxiv,
**PubMed**, HackerNoon); `_tick_dedup` dedups cross-feed on normalized DOI/arXiv. **Zotero
stays in sync through a separate OPTIONAL `ZoteroReader`/`ZoteroWriter` pair**
the tick constructs (Zotero absent → logged skip, retried next tick): (1)
`_zotero_readsync.sync_zotero_read_state` sweeps Zotero's unread `feedItems` and
marks read every guid the app already read — this is what clears the Zotero
unread badge post-migration (`feeds.zotero_read_sync`, default on); (2)
`_tick_dedup.dedup_against_library` checks DOI/arXiv against the REAL Zotero
library (routing the app-RSS source reader there made the guard a silent no-op);
(3) `_outcomes` resolves engagement outcomes via `get_item_membership` on the
Zotero library (the app-RSS reader has no such method — every check died on a
swallowed AttributeError, starving the outcome→golden→retrain loop). The
`feeds.*` knobs are a validated `FeedsConfig` section (`ZS_FEEDS_*` overrides,
`docs/overrides.md`) — previously raw-dict passthrough that goals.yaml silently
dropped. *Known caveat:* PubMed RSS abstracts are often truncated to the
conclusion, so the gate/goal_sim see a partial abstract for PubMed picks.
Deferred upgrade if this hurts ranking: a PMID→efetch abstract backfill in
`integrations/` called before the gate. See
[RSS subscriptions](../../../docs/features.md#rss-subscriptions).

The Today evidence worker journals rule and checklist outcomes in the
[local model journal](../../model_journal.md), including per-item `decided_by`
and fallback model, scope and timing. Fresh fetches used to establish
anonymous cloud eligibility are staged in a per-paper temporary directory,
removed on normal or exception exit; separate shared-cache routes are unchanged.

Today Add reuses a copied deep-review PDF when present, otherwise runs the non-interactive OA acquisition chain; its response separates item materialization from typed per-paper attachment outcomes.

Add/Trash preflight the complete requested batch before opening a Zotero writer
or changing labels/read state. The shared `_load_rows` accepts nonempty positive
SQLite integer PKs, processes duplicates once in first-seen order, and raises
404 for a missing row (including mixed valid/missing batches), never a successful
zero-count reply. HTTP rejects coercible strings/floats/bools with 422. Counts
refer to unique rows. This fixes duplicate IDs within one request, not the
cross-store crash/concurrent-materialization window tracked separately as A057.

Today rescoring reports the full artifact `model_sha256` as `gate_sha`, matching
the reading-score cache and interaction log; a training CSV hash is not a model ID.
It reuses `daily_select._fetch_primary_unhandled` with the slate and its counter:
handled/trash/content/GUID filtering precedes fallback and its cap; mixed SQL/ISO
timestamps are compared as UTC instants. There is no separate rescore candidate
policy; only abstract-less survivors are omitted from gate prediction. Reconstructed
items retain the original numeric feed-item cache key, so unchanged title/abstract
content reuses the live gate's SPECTER2 vectors instead of loading the encoder and
recomputing them after every drain. Legacy rows without a feed-item ID keep their
GUID/row fallback; cache content/revision checks remain unchanged.

Job cancellation returns `cancelling` / `cancelled=false` while work is still
active; poll the existing status endpoint (MCP forwards the same values).
Repeating cancellation remains safe. No new job may start while one is running
or cancelling. Stop checks after reads/pipeline calls and before planning and
the atomic result/queue write prevent subsequent effects. An already-entered
transaction may finish while cancelling; cancellation does not roll it back. Only after every
item thread drains does the worker publish `cancelled`, with no late result.
On process restart a persisted cancellation becomes cancelled, never resumed.
The Triage page shows "Stopping after the current AI call finishes…" while a job is `cancelling`.

Job detail and list APIs expose `active_items: [{item_key, title}]` instead of
the misleading singular `current_item_key`/`current_title`. The worker-owned map
tracks each item before its detail read, updates the title before summarization,
and removes it in `finally` after blocking calls drain (success, failure, timeout
or cancellation). Concurrent items are all visible; completed papers are not
reported as active. Live jobs are pinned during cache trimming, and the list
endpoint overlays their in-memory state onto persisted history.

Activity is process-local, not resumable data: snapshots omit the map, historical
SQLite columns remain unused by the API, and reload/restart reports no active
items until workers actually run. No migration, extra progress writes or timer.
This remains a single-process job runner; a future distributed runner would need
worker-owned leases rather than treating stored activity as proof of live work.

Per-item triage prepares its pending-change plan before storage commits the
result and all pending rows together; queue-disabled jobs skip planning. Resume
skips only successful items and clears previous-attempt errors before retrying
failed/unstarted keys. SQL and planning failures remain visible item errors,
with neither a result nor a partial queue. The job snapshot is a separate
transaction: a process crash after the item commit but before its snapshot can
still replay that item; no exactly-once guarantee or new transaction framework.

A summary deadline signals the shared stop, aborts further items/stages, and
reports a failed job only after in-flight calls settle. Local/remote concurrency
slots therefore remain occupied while threads actually run. The PDF pipeline
checks its optional cancellation event between extraction, corpus matching,
chunk calls, refinement/retry and triage; it reuses the abstract pipeline's
refinement and triage helpers. Existing synchronous callers need no event.
Python cannot interrupt a native call or withdraw an already-submitted provider
request: timeouts/cancellation may take longer than the configured deadline,
and the current call may still incur cost. For a forcibly bounded local stop,
process isolation is required. No detached thread is declared terminal here.

Successful model-refined abstract summaries expose `should_deep_read="No"` in
legacy response JSON. The shared live/Doctor abstract boundary owns this projection,
not the model's wording. Received refinement and triage input remain unchanged;
PDF advice, other fields, scoring and failure propagation retain their contracts.
This is not a scientific-quality verdict or the full-text reading policy, and it
does not rewrite saved summaries or add model calls.

Refinement validates JSON against `RefinedSummary`. Its single existing repair
attempt receives that model's canonical JSON schema and the actual parse/validation
error, rather than a duplicate key list. Repair preserves the analysis; invalid
repair still raises. Field normalization, source constraints and call budgets
are unchanged; valid output never triggers repair.

The default refinement prompt preserves source evidence status in each finding
and overview: measured/observed results remain distinct from retrospective
simulations, projections and hypothetical/theoretical outcomes. Conditional
wording, population/experiment scope and author attribution stay visible;
correlation is not rewritten as causation. Custom `prompts.refine` overrides
replace this default. Prompt-contract tests check instruction presence and
rendering only; source-grounded live review must validate actual faithfulness.

A source goes to the model whole up to the feed provider's effective window (`_paper_body.text_cap`, context window minus prompt/output reserves; ~683k chars with remote defaults). A non-lean provider can set `deep_review_context_window_tokens` for an explicit whole-body window, including on a loopback OpenAI-compatible shim. Local providers without that override and lean providers use their configured caps; longer sources are mapped.

Long full-text inputs reuse the library's source-safe mapper and the existing
`quality_review.map_chunk_chars` setting instead of two unbounded halves. Maps
run through `_map_reduce.map_chunks` (the deep-review map step) with the feed stage's
`services.llm.concurrency.deep_review_sub_concurrency` — parallel on a remote provider, serial on a local
one — and a cancellation check before each chunk (a stop skips chunks not yet started; calls
in flight finish first). Only explicit output truncation is
subdivided down to the existing minimum work size. Empty or exhausted segments
still fail before refinement. Generated notes remain derived context, not original
source evidence; numerical scoring, providers and output-token limits are unchanged.

Refinement receives the trusted UTC runtime date and distinguishes experimental
phases, author interpretations, conditional outcomes and proposed adaptations.
Study safeguards and measurement uncertainty associations must be source-explicit.
When a triage model's proposed priority differs from composite mapping, the response
labels the computed priority as authoritative and retains the model assessment as
its pre-mapping explanation. This does not change scores or promote suggestions.

Prompt rendering escapes delimiter-like markup in title, abstract, PDF text,
complete summary JSON and corpus context before insertion into the existing
untrusted wrappers. DOI and auxiliary goal/collection metadata use the shared
escaped wrapper. This protects the structural boundary, not semantic immunity to
prompt injection; custom templates still own their placement of source fields.

**Boundaries:** imports `model/` (gate), `zotero/` (pending), the library's existing
source mapper, and shared scoring; standard services rules.

`triage_jobs.list_triage_jobs(active_only=True)` queries persisted `running` and
`cancelling` rows before applying the display limit, so status readers can find
an older active job after many newer terminal jobs have accumulated.

Refinement's private `_json_output` boundary validates whole JSON directly, or
scans balanced outer objects/arrays in narrative text using the standard JSON
parser and the supplied model contract. Nested examples are not candidates.
Exactly one schema-valid decoded root is required; identical decoded repeats
are allowed, differing valid roots are ambiguous and use the same single repair
attempt (invalid repair propagates). The shared `llm/json_response.extract_json_blob` and decoded
output capture/telemetry are unchanged. Candidate spans do not overlap: scanning
and decoding work is bounded by input characters, without suffix retries or regex.

Method/code artifacts are checked after the existing typed parse/one repair,
before triage, response assembly or persistence. Both typed parse attempts retain
nonempty candidate literals through validation context; whitespace-padded URLs are
rejected and receipted rather than silently trimmed. Legacy decoding keeps its
existing cleanup. Each candidate must exactly equal
a complete HTTP(S) token in the original text or bound title/DOI/abstract, or an
eligible whole raw PDF annotation URI. Case, percent escapes, query, fragment and
literal punctuation are not normalized; substring/prefix and nested URLs inside
containing URI tokens do not authorize links. Markdown labels/destinations retain
their own bounded scopes. A bare DOI does not authorize a synthesized DOI URL.
This is source membership, not a contribution-role or scientific-support verdict:
an unrelated cited repository can be an exact member and must still be excluded
by refinement/human review. No extra classifier, LLM stage, artifact fetch or execution.

Long PDF maps remain generated context, never admission authority. A suffix of
whole original URI occurrence windows (200 source characters either side) supplements
the first refinement call, including custom templates, within the existing
`quality_review.map_chunk_chars` rendered-character budget. Overlaps share context;
over-budget windows are skipped intact, not clipped. Matched/retained counts expose
URI-window coverage only, excluding URI-free and annotation-only evidence; missing
windows do not prove source absence. Excerpts use the existing escaped untrusted
data boundary. Direct PDFs, abstract/Doctor and URI-free long inputs add no suffix;
repair remains schema-only with the original single-call budget.

Rejected candidates append to `Settings.data_dir/method-artifact-rejections.jsonl`
with field/index, candidate, first/repair phase, grammar version and full original
text/metadata hashes; PDF cases also record document and annotation-tuple hashes.
Receipt I/O precedes returning a filtered copy and failures propagate without
another repair. The process-local lock preserves concurrent JSONL records, not a
cross-process audit transaction. Logs can contain sensitive source URLs; keep them
local. Write-free Doctor rejects a nonmember before Settings/state/receipt I/O.
Access, capture, model and unrecovered schema failures remain errors, never `null`.
Absent/null, empty legacy objects, artifact-only objects and supported no-code
methods keep the existing schema behavior; admission does not invent a meaningful
method or convert a rejected object to null. Existing JSON response, feed payload,
restart reconstruction and note rendering are reused without migrations or
retrospective validation of saved summaries.

Regression selectors: `tests/test_method_{source_admission,lexical_preservation,pdf_authority,original_context,context_selection}.py`,
`tests/test_pdf_source_authority.py`, `tests/test_summarization_repair.py`,
`tests/test_triage_long_source.py`, `tests/test_triage_job_cancellation.py`,
`tests/test_method_and_code.py`, `tests/test_method_persistence.py`, and
`tests/test_delayed_materialization.py`.
These synthetic/scripted oracles establish mechanical contracts only when run.
Issue #10's six frozen public papers through effective production refinement,
source-evidence judgement, useful no-code/null decisions and human/native-note
acceptance remain separate, unestablished evidence; no issue closure is implied.

Triage receives the complete canonical `RefinedSummary` JSON inside the existing
untrusted summary boundary, not an executive-only excerpt. Methods, findings,
limitations and optional artifacts remain available without new calls or scoring
changes. Default refinement preserves conditional effect directions and Results
exceptions, failed versus absent validation, and repository versus reproducibility
evidence. Instruction-presence tests are not scientific-faithfulness evaluations.

The existing daemon training-ledger producer is retained with its original synthetic-trainer regression suite. It appends retained artifact identities only after install/rescore; this packaging adds no fitting, inference or new identity authority.

The original private corpus-prefilter provenance marker is retained with the optional practitioner diagnostic; the marker is not an LLM/public JSON field. No new scoring rule is introduced.

The existing question/native source stack carries the original post-commit materialization/verdict/recovery mirror callers. No new delivery controller or source-derived action is designed here.

File, JSON-write and timestamp helpers (`atomic_write`, `write_json_atomic`, `now_iso_z`, `connect_sqlite_ro`, …) come from `services/_io`, not `_common`.
