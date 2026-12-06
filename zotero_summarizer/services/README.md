# services — business logic, grouped by domain

The validated [environment override registry](../../docs/overrides.md) includes
string choices such as `ZS_QUALITY_GATE_MODE` and `ZS_TODAY_RANKER`. The config
schema, not the registry's string caster, validates the choices. Startup pins
the effective Today ranker on `RuntimeState`.

`_adapters.build_llm(..., local_only=True)` admits literal loopback before loading
OnPrem, rechecks every sent HTTP URL, and reuses the existing owned no-proxy/
no-redirect transport with retries/cache disabled. This ordinary privacy option is
separate from Setup verification/load admission and rejects their combination;
existing callers are unchanged. Declared no-auth requires the factory's explicit
request timeout, not a new fallback literal. `no_transport_retries=True` disables
OpenAI SDK retries at construction and carries the policy to the larger-output sibling.
Sync OpenAI response-wrapper control
is reconstructed from the OnPrem owner after header scrubbing, never inherited
from ambient headers. Caller close owns the transport. It neither loads
weights directly nor certifies an inference runtime/hardware envelope.

Verification adapters pass explicit per-invocation request ownership to the native
client boundary. Setup owns safety-state persistence; integration callbacks do not
import services. Ordinary LLM construction, cache and user-facing consent owners
remain separate from verification and its cleanup. An inline admission/header
refusal in the owned HTTPX pre-send hook records positive no-dispatch for its exact
expected request. It cannot erase a previous transport start, fabricate a terminal,
clear an unrelated HOLD or infer remote termination.

Config reads expose an opaque `_revision`; full-config HTTP replacements require
that saved revision and refuse stale/missing values. Connection-task scoped writes
reuse the canonical registry/config writer with a shared nonwaiting publication
lock and no model/embedding work. Lifecycle stamps loaded config bytes on RuntimeState;
another process's disk change refuses edits until server reload instead of merging
against stale runtime state. App auth/source owners share admission; external
uninstrumented edits remain outside the guarantee. See the LLM package contract.

Domain workflows live here alongside shared infrastructure at the top level.
The canonical package map is [docs/architecture.md](../../docs/architecture.md#code-map);
each package README owns its detailed contract.

Startup RSS limits are read when scheduling, after the project `.env` loads;
partial feed failures are returned by the reader and logged with the result.
An entirely failed refresh or unexpected error is logged with its traceback in
the startup task, preventing an unobserved asyncio task exception.

Startup reads the classifier from `Settings.model_dir`, the same project-local
path used by training, API reads and the daemon worker. ZIP archives take
precedence over legacy joblib files; loading errors propagate rather than silently
triggering a replacement model.
Startup reuses the gate-install quality label: unavailable Spearman is `n/a`,
while a measured zero remains `0.000`.
When Zotero corpus import is available, startup completes that reconciliation
before comparing classifier inputs or retraining, so dependency/model encoder
changes cannot expose the trainer to a half-migrated embedding table.
`ZS_AUTOMATIC_GATE_UPDATES=0` disables automatic classifier retraining and startup
rescoring, including the deferred post-corpus path, without disabling the cached
gate or explicit training/rescore commands. Missing/incompatible required cached
artifacts refuse startup in this mode. The default preserves ordinary launches;
corpus import, RSS, job recovery and review prewarm keep their separate controls.
When Today preparation is enabled at startup, it runs before both library prewarms;
otherwise the prewarms keep their immediate startup schedule.

`lifecycle.startup(background=False)` initializes dry-run clients/caches but
does not resume persisted jobs, refresh RSS, train/rescore the gate, import the
corpus or launch prewarm workers. Startup prepares the existing OpenAlex cache
schema even when optional metadata clients are disabled, so first Discovery client
construction cannot mutate the corpus DB after its context fingerprint was read. The feed dry-run CLI uses this mode; an absent
or incompatible required cached gate fails explicitly instead of training.

```
              ┌─────────── shared/infra (top level) ───────────┐
              │ _common _io _adapters lifecycle run_log         │
              │ interaction_log config health results            │
              │ corpus emoji_signals                             │
              └────────────────────────────────────────────────┘
   triage/ ──gate──> model/ ──trains on──> golden/ <──labels── library/
      │  (RSS daemon)        (relevance ML)   (dataset)  (Stage-2 reading)
      └────────────────────────────> zotero/ (queue + apply writes)
   mobile PWA ←typed mutations/cursor→ sync/ ──> golden label history
   research_feed/ ──projects existing RSS + deep reviews──> weekly digest
   conferences/ ──Crossref on an explicit click──> data/conferences/ (read by nothing else)
   card/ ──reuses library full-text + code cascade + OpenAlex──> Today card facts
```

`card/` computes the owner's per-paper decision facts on demand (Today top-K and
paper open) by REUSING existing machinery — the library full-text chain, the
`_code_link` cascade + `integrations.github` liveness, OpenAlex and the PDF header.
Results are cached as JSON under `Settings.card_facts_dir` keyed by stable
arXiv/DOI identity (alias-robust), with per-fact TTLs; no new DB table, no LLM.

Setup-only `_adapters.build_llm(verification=True)` owns an HTTP transport with
retries, cache, environment proxies and redirects disabled. It installs the
observed model/terminal guard before OnPrem discards metadata and closes the
transport on construction failure or callback completion. Ordinary clients keep
their prior options; all setup local-LLM requests must first pass admission.

`_common.to_text` and `_common.unique_non_empty_strings` re-export `integrations.llm.to_text` and `domain.unique_non_empty_strings` (one implementation each).
`_common.normalized_title_key` supplies the title-only display key to Library and Today;
each caller owns ranking and which copies to keep.
`golden/feedback_analysis/provenance.unique_object` is the one duplicate-key JSON object hook (inputs reuse it).

LLM-output JSON parsing (`extract_json_blob`, `safe_parse_response_json`) lives in `llm/json_response.py`.

Shared files: `_common` (settings/state accessors, logging, `html_to_text`, `clamp`, `is_app_rss_source`);
`_io` (leaf: sqlite-ro/now_iso/now_iso_z and
`atomic_write` (callback) + `write_json_atomic`
(dict→JSON; keyword-only `indent=None`, default output unchanged) for tmp+replace artifact/cache writes. JSON publication delegates to
the callback writer: both use a unique sibling staging file per invocation and
clean it up on failure. They do not serialize read–modify–write operations or
promise power-loss durability (`fsync`);
`read_json_or_empty` (their read
counterpart: missing state file → `{}`, an EXISTING-but-corrupt file raises),
`is_app_rss_source` (the one definition of "row came from the app-RSS reader", in `_common`),
NaN-rejecting `clamp` (in `_common`); `emoji_signals`
bins via `domain` so label derivation == prediction; `config_io.read_config` (goals.yaml load/save lives in `config_io.py`, not `_common`) applies the
strict-offline override after env config, disabling prestige, OpenReview, and
full-text refinement. `settings.offline_requested` is the one toggle used by
RSS, uncached PDF, library acquisition, and Search network boundaries; the LLM-concurrency gates (`services/llm/concurrency.py`)
`effective_llm_concurrency` (triage per-item fan-out, remote→`TRIAGE_JOB_CONCURRENCY`),
`deep_review_fleet_concurrency` (papers reviewed at once: `quality_review.fleet_papers`, else
remote→`max_sub_concurrency`, else all N — NOT the triage knob, so a remote batch isn't throttled
by the local-RAM cap) and `deep_review_sub_concurrency` (LLM calls in flight inside one paper:
`quality_review.calls_per_paper`, else `max_sub_concurrency`) — both set separately; all local→serial,
shared so the daemon, deep-review job, and `verify-deep-review` CLI never drift),
`_adapters` uses the installed dependency, or an explicitly configured `ONPREM_PATH`
source checkout; it never guesses a developer checkout location.
(`build_llm`: OpenAI-compatible client via OnPrem — threads the
configured request timeout and per-provider `temperature` (default 0, deterministic);
registers the completion guard before OnPrem discards finish reason/token usage;
non-verification clients keep a `rebuild` closure so `with_larger_output()` can build a same-settings sibling with a doubled reply budget;
`build_pdf_extractor`.
All LLM clients are constructed through `services/llm/factory`, which calls
`build_llm` for `openai`-type providers. Its `resolve_stage_client(runtime_state,
stage, ...)` owns snapshot/identity checks and lazy cache admission; `RuntimeState`
retains cache/lock/generation/invalidation and models-only provider metadata,
without importing services or API code), `lifecycle` (startup composition root — small `_init_*`
builders wire each singleton onto `RuntimeState`; startup sets the default triage DB path via `repositories.set_db_path()`; LLM clients are NOT built here,
they resolve lazily per stage so startup never depends on a provider being reachable;
`_init_metadata_clients` builds the THREE optional network clients — OpenAlex prestige,
Unpaywall full-text, and the authenticated OpenReview peer-review Search source
(`OpenReviewClient`, host-locked, creds read from env INSIDE the client so only
whether-they-resolved is logged) — all sharing the one `OpenAlexCache` TTL store;
`_init_classifier_gate` schedules a background Today-slate rescore when it loads a
cached gate with an unchanged golden sha, so an offline-trained model reflects on the
next start without a manual `rescore-slate`; `startup` then runs a loud **readiness
sweep** (`readiness.all_statuses`) so a missing critical dep — e.g. `lightgbm`, which
once silently left the gate `None` and made the backlog drain spin without progress —
is logged at once instead of discovered later; the tail of `startup` also calls
`library.deep_review_prewarm.schedule_on_startup`, which background-warms the top-K
not-yet-cached deep reviews when `quality_review.prewarm_on_startup_k` > 0 so the first
paper open is instant, then `library.review_fleet.prewarm.schedule_on_startup`, which
PRE-DECIDES a `proposed_verdict` for those same top-K picks — reusing the just-warmed
deep reviews, no extra model load — so the user Confirms/Overrides instead of deciding
from scratch),
`readiness` (subsystem fail-fast: stateless on-demand checkers — `check_dependency`
(importable?) + `check_classifier_gate` (live gate? else surfaces the retrain-failure
reason vs "training" vs missing dep) — feeding ONE signal to three surfaces: the boot
log, the additive `subsystems[]` on `GET /api/setup/status`, and `require(name)` →
`503` so an action that MANDATORILY needs a dead subsystem fails fast with the real
reason instead of degrading silently; new subsystem = one checker + one row),
`run_log` (run IDs combine a readable timestamp with a stdlib UUID, so same-second
and concurrent commands cannot share report paths; latest-per-classifier reads
append order, not lexical ID order),
`interaction_log` (append-only **agentic interaction log** → `data/interaction-events.jsonl`; label events carry `post_read` when the change was made after the paper had a usable published review:
one immutable JSON line per human reading decision — including explicit `label_transition`
assignment/change/retraction events with separate prior-user/current-user/model values — plus
the daemon's 7-day behavioural outcome; reuses `run_log`'s NDJSON appender,
stamps `git_commit` + the live gate's full artifact `model_sha256` so drift is attributable to a
model version. The live verdict tables UPSERT/DELETE and lose the trajectory; this keeps it
for offline improvement. Identity lookup and append failures propagate.
Emitted by the shared `golden.label_verdicts` command used by every deliberate label writer,
the legacy verdict feedback paths, and the outcome daemon — `results` also calls it. The JSONL
append still follows the current-label commit, not a transactional outbox; failure
does not roll back that prior durable decision),
`config` (GET/PUT `/api/config`; PUT persists user-owned keys and selected
operational fields via `config_io.write_user_config`, preserving the existing
hand-authored `today` section; re-applies `ZS_*` env before the hot-swap; invalidates stage
clients; does not validate provider availability; an edit to `research_goals` schedules a
background Today-slate rescore so persisted per-item `goal_sims` — the slate's
rank-blend input — don't go stale against the new goals),
`config_io` (goals.yaml `read_config`/`write_user_config`/`write_config_atomic`/`derive_num_ctx`, import-light so low-level services can use it; `read_config` layers `config_overrides` and skips local `num_ctx` derivation when the provider declares an explicit whole-body review window),
`config_overrides` (auto-derived `ZS_*` env override registry for system-owned
knobs — `apply_env_overrides` re-validates, `render_overrides_doc`
generates `docs/overrides.md`; precedence: code default < `goals.yaml` < `ZS_*` env;
`read_config` additionally forces `prestige.enabled` off under `ZS_OFFLINE` so the
now-default-on OpenAlex prestige never hits the network air-gapped),
`health` (reports `starting` until the runtime config exists and exposes the effective local-model device policy as `auto` or `cpu`, without probing accelerators), `results` (`dashboard_results(item_keys="a,b")` = batch latest-row lookup, ≤200 keys),
`corpus` (embeddings/affinity), `emoji_signals`
(emoji→engagement taxonomy; `READ_EMOJIS` = non-meta engagement emojis only, used by the library read/hide partition).

**Boundaries:** may import `storage/`, `integrations/`, `models`, and
`api.errors`. Must NOT import `api.app` or `api.routes` (enforced). New modules
go in a domain subpackage, not at the top level.

`results.submit_triage_feedback` delegates approve/reject replacement to the
shared atomic feedback writer; it no longer deletes the opposite verdict first.
A failed feedback insert preserves the prior decision and emits neither a log
entry nor pending tags. Logging and tag queueing still follow the feedback
commit: their own failures propagate but do not undo the committed decision.

`results.calibration_metrics` owns observed feedback reporting alongside the
feedback command; the unrelated corpus service no longer forwards this work.
The 7-day, 30-day and all-time periods use one storage snapshot and the priority
saved with each item's latest explicit decision. Unknown legacy priorities count
as feedback but not matched predictions; undefined ratios remain `null`, never
filled from a later result. Storage failures propagate. These are descriptive
metrics on reviewed triage results, not unbiased classifier-gate recall: no
counterfactual cohort, model-version attribution or sampling weights are claimed.

An enabled corpus requires a working encoder: startup and config updates propagate
load/encode failures, without fallback vectors. A disabled corpus does not load
the encoder or rewrite goals. Targeted post-edit refresh also skips reader/cache,
lock and inferred-feedback I/O while corpus is OFF; it does not undo the preceding
native edit. Missing reader/cache still returns before configuration access.
Background corpus import logs and rethrows failures
to the task owner/event loop instead of reporting a successful partial import.

Background corpus import reads the existing whole-library listing once, unions
its keys with all cached keys, then delegates batches to the same detail-based
refresh used after user edits. One converter derives annotation/note counts from
the reader's lists and preserves collection paths; the old zero-count listing
converter is removed. Resync observes both additions and removals of engagement
without re-embedding unchanged text. This uses one detailed local read per item;
batch engagement reads are the next step only if sync latency warrants them.
The same converter preserves DOI for corpus self-exclusion. Full corpus matching
passes the summary request's DOI, matching the classifier auxiliary path; goals
remain independent of the candidate's own engagement.

Each refresh checks details under the existing corpus-write lock. Only explicit
`None` (deleted, trashed or no longer a user-library paper) removes a mirrored
row; malformed details and read errors raise. A missing listing entry alone
does not authorize deletion. Current rows and confirmed-missing keys commit in
one corpus transaction, so a failed batch retains its previous rows. Vector and
BM25 caches observe the resulting DB fingerprint change. Restored items are
imported again normally; original Zotero data and historical feedback are never
deleted. The removed `import_corpus_items` wrapper had only this caller.
The listing is an in-memory snapshot and commits are per batch, not an atomic
whole-library/cross-database snapshot. A later failed batch leaves earlier
successful batches committed; inferred feedback still follows the corpus commit.
