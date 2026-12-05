# cli — the `zotero-summarizer` command-line interface

The `_telegram-child` has three purposes: `auth` (interactive terminal only), `digest`
(the Settings 'Collect' action: `collect_pages` + digest, persisted in-child as
`telegram-today.json`) and `comments` (Weekly «Load discussions»: reads the comments of the
post ids in `--source-ids`, saved as conversation snapshots; no model). It retains the dedicated session/fuse/lease and a receipt
verified before the parent proceeds (`integrations.telegram_child.run_child` spawns it; `cli/_telegram.py` holds the child body); failures expose bounded status codes, never raw
SDK messages/account paths. The `conversations` purpose and its v2 bundle export were
removed (retired; historical bundles stay readable in Weekly).

`faithbench interpretation` inspects a frozen recipe by default, without provider
construction or output effects. Explicit `--run --capture-local` records a private
A/B/C attempt; its stage clients resolve through `services.llm.factory` using
invocation-local `RuntimeState` cache state. `--run-id` exports blinded human
packets, and `--labels` scores an existing run. If no non-null human score is supplied,
assigned execution errors alone leave the result inconclusive. Inconsistent/unconsented flags
refuse at the existing pre-Settings validator, including the real dispatcher; a missing
recipe (no `--recipe`/`ZS_INTERPRETATION_RECIPE`, or a nonexistent file) is a usage error
(exit 2). A runnable synthetic recipe: `python -m tools.method_validation.examples OUT_DIR`
([tools/method_validation/README.md](../../tools/method_validation/README.md#synthetic-examples)). See
[experiment overview](../../docs/features.md#interpretation-experiment).

`serve` probes its port (IPv4 and IPv6; only EADDRINUSE counts as busy) before any app startup: a busy port prints one error and exits 1 at
once (lifespan startup launches prewarm/RSS/import workers that otherwise outlive the failed
bind). `feeds select-daily` bootstraps with `background=False` for the same reason — a read-only
preview must not start daemon workers (it used to linger for minutes). `goldenset restore-model`
with an unknown snapshot prints one line (exit 2, points at `model-history`) and, on success,
"Restart the daemon to load the restored model."

`verify-deep-review` uses the same provider-context cap as the deep-review worker for lean routes.

Each command group lives in its own module and owns both its handlers and its
argparse registration. `__init__.build_parser()` just wires the groups together,
so no single file holds the whole parser. `feeds tick --force-daily` was removed:
a daemon tick can no longer auto-Add or reject a pick. `feeds select-daily`
is a read-only diagnostic preview; reviewed user Adds use Today/Review.

```
__init__.build_parser()
   ├─ register_app(subparsers)        # _app.py:     serve · serve-mobile · mcp · migrate · smoke-test · prefetch-models · verify-deep-review
   ├─ register_setup(subparsers)      # _setup.py:   setup · doctor · calibrate
   ├─ register_feeds(subparsers)      # _feeds.py:   feeds run/list/serve/tick/preview/select-daily
   ├─ register_goldenset(subparsers)  # _goldenset.py: export · train-classifier · eval-baseline · tune · suggest-labels
          ├─ register_goldenset_backup(gs_sub)    # _goldenset_backup.py: model-history · restore-model
          ├─ register_goldenset_classify(gs_sub)  # _goldenset_classify.py: classify · classify-llm
          ├─ register_goldenset_predict(gs_sub)   # _goldenset_predict.py:  predict-feed · analyze-notes · compare
          ├─ register_goldenset_migrate(gs_sub)   # _goldenset_migrate.py:  migrate-verdicts-to-zotero
          ├─ register_goldenset_setup_tag_colors(gs_sub)  # _goldenset_setup_colors.py: setup-tag-colors
          └─ register_goldenset_feedback(gs_sub)  # _goldenset_feedback.py: analyze-feedback
   ├─ register_faithbench(subparsers)  # _faithbench.py: faithbench build/run/judge/report/interpretation
   ├─ register_research_feed(...)      # _research_feed.py: research-feed run/view/telegram-auth
   ├─ register_review_feedback(...)    # _review_feedback.py: review-feedback list/check
   ├─ register_similar(subparsers)     # _similar.py: similar "<query>" [--limit N] [--json]
   └─ register_candidates(subparsers)  # _candidates.py: candidates <note.md> [--limit N]
main() = parse args → validate command budgets → selected Settings/.env → offline flags → dispatch
```

| file | responsibility |
|---|---|
| `__init__.py` | `build_parser()` + `main()` (the entry point `zotero-summarizer`) |
| `__main__.py` | enables `python -m zotero_summarizer.cli` |
| `_review_feedback.py` | `review-feedback list` (one line per saved evidence package: paper, parts and reasons, snapshot status, checks) and `review-feedback check KEY [--part P] [--set PART=confirmed\|rejected\|unclear --note …]` (each part's shown text, its reasons, and where its phrases and quotes occur in `source.txt`; `--set` writes `check.json`). Local files only under `Settings.review_feedback_dir`: no model, no network, no database; both mark a snapshot `pending` for over 10 minutes as `interrupted` (the app retries it on the next save) |
| `_similar.py` | `similar "<query>" [--limit 10] [--json]`: the app's «Meaning» search without the server. Builds the minimal runtime (goals.yaml config, `EmbeddingCache`, `ZoteroReader`; no gate, no data writes, no background workers), waits ≤20 s for the cross-encoder (else fusion order, flagged), then calls `reading_queue.build_reading_queue(search=q, semantic=True, include_read=True, include_abstract=True)` — the same call as `GET /api/library/reading-queue?semantic=true&include_read=true`, so results equal the app's. Prints a flags line (`semantic`, `reranked`, `zotero_copy=fresh\|stale since …`) then one line per paper: rank · title · year · first author · read/unread · why_reason (≤160; `-` without a loaded gate) · `zotero://select/library/items/KEY`; `--json` prints the items. Exit 1 with one stderr line when the corpus is off, there are no candidates or the runtime fails; a 55 s watchdog exits 3. Ends with `os._exit` so a model-load thread cannot keep the process alive |
| `_candidates.py` | `candidates <note.md> [--limit 10]`: papers to offer for one Obsidian note (the vault's «Кандидаты из Zotero» button runs it). Read-only: the `feed` stage's model, built with `local_only=True` (loopback only, so the note never leaves the machine), turns the note into an English query; `similar`'s bootstrap and search return 15 papers; `services/library/note_candidates` drops papers the note already links or was offered, deep-review grade D and the model's «no». Prints one JSON object (`query`, `lines` — Markdown links with the review grade, `keys`, `searched`, `dropped`, `stale_since`, `seconds`); the button merges the lines into the note. Exit 1 with one stderr line on failure; a 150 s watchdog exits 3; ends with `os._exit` |
| `_helpers.py` | shared CLI helpers: feed-id resolution, run-log writing, slugs |
| `_app.py` | `serve` (uvicorn `api.app:create_app`, `factory=True`; leaves existing listeners intact and reports a bind error on an occupied port; the process-killing helper and `--no-kill` option are removed) / `mcp` / `migrate` / `smoke-test` / `prefetch-models` (download the ML models for offline use; `--check` reports cache status; includes the MiniCheck claim-checker only when `quality_review.shadow_claim_check` is on). `__init__.apply_offline_env()` projects the selected Settings environment before handler model imports; importing CLI or building its parser reads no default `.env` or model SDK. `ZS_OFFLINE`/`HF_HUB_OFFLINE` still select cache-only model loading. `verify-deep-review` runs the real digest + quality path headlessly against the live `deep_review` model on ONE already-built paper's cached `qa_text` (`--item-key`, default `4NIMLFMV`; `--with-goals` adds the heavier goal board) — prints per-phase timing + the digest JSON; the end-to-end "does a review actually produce a digest" check without Zotero or the server. It computes `sub_concurrency` via the SAME `_common.deep_review_sub_concurrency` helper the background job uses (and prints it in the tier line), so its wall-clock is a faithful production receipt — a remote provider's rubric/goal sub-calls run in parallel here exactly as they would in the app. `--provider`/`--model` override the deep_review stage for THIS run only (e.g. `--provider default --model qwen3.5:4b` to drive the pipeline against a local ollama model when the configured provider is unreachable/over-budget) |
| `_mobile_serve.py` | Explicit `serve-mobile --origin HTTPS_TS_ORIGIN --owner-login EXACT_LOGIN`: owned private Unix by default. `--trusted-loopback-port PORT` consciously trusts local host processes and binds only 127.0.0.1:PORT (1024..65535), retaining owner/HTTPS admission. Never auto-falls back or configures Tailscale. Original signal/resource lifetime covers both transports. |
| `_setup.py` | `setup` reuses bootstrap/path/goals services; `--mode local --profile light\|balanced\|existing` resolves the same hardware-gated profile definitions as web and prints (never runs) an explicit model pull command. Hosted and skip/no-LLM paths remain. `doctor [--json|--fix|--check id]` runs the shared persisted real-pipeline checklist; `calibrate` retains measured hardware/endpoint tuning and prints per-paper progress lines to stderr. |
| `_feeds.py` | the `feeds` subcommands (drive the RSS daemon). `feeds list --json` exposes `last_check_error` as last-source-issue text: the exact `RssNamespaceWarning:` marker is nonfatal, not an attempt-failed flag. Refresh counts/`errors[]` describe actual commits/failures; listing does not refresh or clear the saved issue. |
| `_goldenset.py` | golden-set export + ML lifecycle (train/eval/tune/suggest) + group wiring. Export defaults to full source abstracts; `--abstract-chars N` is an explicit optional cap, not a training default. |
| `_goldenset_classify.py` · `_goldenset_predict.py` | the heavier classify/predict/analyze commands (`classify-llm` runs any OpenAI-compatible model) |
| `_goldenset_migrate.py` | `migrate-verdicts-to-zotero` — one-time transfer of in-app verdicts (`label_verdicts`) into Zotero `label:<priority>` tags (`--dry-run`, idempotent, library items only, single batch backup) |
| `_goldenset_setup_colors.py` | `setup-tag-colors` — prints the one-time Zotero setup (colors + number keys 1-4 for the four `label:<priority>` tags) for native keypress labeling. Non-destructive (prints the plan; writes nothing into your synced Zotero settings); `--json` for machine output |
| `_faithbench.py` | `faithbench build/run/judge/report` — faithfulness mini-benchmark of the deep_review-stage model (span-verified QA + traps + review-claim grounding). Build stages the review CSV before publishing the immutable benchmark file as its version marker; QA runs require explicit approval of every generated review-CSV row and bind that CSV hash into the manifest. `build --max-builder-windows` bounds contiguous 6,000-character source windows per paper; its CLI/env/default precedence, preflight behavior and cost are documented below. `run` is resumable via `--run-id` and takes `--provider/--model` to sweep a model for THIS run only (no goals.yaml edit; recorded in the manifest); `judge` uses the pinned remote judge (`CUSTOM_BASE_URL`/`CUSTOM_API_KEY`). See `services/faithbench/README.md` |
| `_research_feed.py` / `_telegram.py` | `research-feed run` produces RSS or explicitly selected Telegram reports; `view` prints retained Markdown without processing (a non-`.md` or missing report is a one-line `error:` with exit 2); `telegram-auth` owns explicit interactive authorization. RSS generation reuses deep review unless `--cached-only` (papers without a cached triage are listed by title but do not make the exit code 1); queuing Zotero changes requires `--queue-zotero`. A generating run prints plain progress on stderr (screening count, «screened N/M», the full-text review step). |

`similar` and `candidates` share `_similar._run_with_watchdog`: each supplies its own runner and deadline;
normal completion flushes both streams before the hard exit.

Handlers use lazy imports inside the function bodies to keep CLI startup fast.

`serve` refuses non-loopback binds at parser and handler boundaries and disables
proxy-header rewriting. `serve-mobile` defaults to an explicit POSIX Unix command;
project/data ancestry must be owner-controlled, private socket paths are never
silently replaced, and no foreign process is stopped. Where an installed gateway
cannot dial private Unix (for example, a sandboxed macOS extension), consciously
select `--trusted-loopback-port PORT`;this trusts local host processes, not merely
same-UID/root. It binds only 127.0.0.1, requires exact owner/HTTPS metadata for the
whole app, and refuses an occupied port without killing its owner. Configure
Tailscale Serve separately to proxy `http://127.0.0.1:PORT`;never expose this backend
to LAN/Funnel or silently choose TCP after a Unix failure. Signal capture covers the
whole socket lifetime, including bind and pre-server startup, and replays the
interruption only after owned cleanup. The CLI itself never configures Tailscale;
the `make iphone` launcher ([`tools/serve-iphone.sh`](../../tools/serve-iphone.sh))
reads the owner/origin from `tailscale status --json`, maps Serve HTTPS:443 to
`127.0.0.1:8000` while it runs and starts this command with `--trusted-loopback-port 8000`.
General limits are described in
[remote-access boundary](../../docs/features.md#remote-access).

Faithbench run IDs are single ASCII alphanumeric/underscore/hyphen names, not
paths. The common run/judge/report path resolver rejects traversal and symlink
escapes outside the selected project's `data/faithbench/runs/` directory.
Faithbench validates numeric and comma-separated options before Settings/handler
I/O. Builds need at least two papers and positive QA/trap counts; runs need positive
repetitions and optional QA limits, nonempty duplicate-free conditions/tracks from
the supported names. `--limit` requires the QA track. Parsed `RunOptions` are reused
by the handler with only provider concurrency applied afterward; invalid input
exits with argparse status 2, not a successful zero-work run. For builds,
`--max-builder-windows` accepts 1–256; precedence is explicit CLI option > shell
`ZS_FAITHBENCH_QA_MAX_BUILDER_WINDOWS` > the selected project's `.env` value for
that key > default (32). The effective per-paper budget is recorded in benchmark
metadata, and every selected paper is preflighted before the first builder inference
call. Each additional 6,000-character window adds a builder request and cost.
Run records its QA limit and binds the benchmark hash to the exact parsed bytes;
resume refuses a changed limit. Judge/report reject a missing/malformed or changed
benchmark SHA before judging/publication. Report owns artifact loading, not a second
CLI-supplied copy of the items/manifest/path. Run identity additionally binds
resolved model/decomposer profiles, full config, prompt/schema/source hashes,
timeout, semantic benchmark content and execution options before any provider
client is built. The runner independently repeats the guard before journal repair
or model work. Legacy unidentified runs remain intact but require a new run ID.

`goldenset classify` and `classify-llm` snapshot hybrid ground truth before model
work and evaluate current results against that same snapshot. The shared CSV
reader and hybrid overlay are reused; publishing predictions does not overwrite
source labels. CV/holdout keys come from the current report, and a limited LLM run
does not score old columns on unprocessed rows. Verdict changes during a run apply
to the next run, not its metrics.
Both commands take rows and `input_csv_sha256_prefix` from one read before model
work or prediction publication. Later CSV replacement cannot change the logged
input hash. The hash describes the whole source CSV snapshot, before hybrid labels
and optional filters; it does not claim to hash the cross-store effective dataset.

All ML lifecycle commands use the selected project's effective label overlay:
`train-classifier` passes `triage_db_path` for both forced training and cached
loading; `eval-baseline` (including learning curves), `tune`, `predict-feed` and
Tier-3 `calibrate` apply the same `hybrid_gt.apply_hybrid` before model work.
This includes continuous targets, machine-add outcome tiers and retraction
filtering, without rewriting the golden source. Changed verdicts invalidate
model reuse through the existing training-input identity. Missing/broken stores
raise; CLI does not silently switch to raw CSV labels. Fold/feature leakage is
separate from label routing.

`predict-feed` reads the advertised bounded unread pool; the orphaned
`exclude_annotated` branch (no parser option ever supplied it) is removed.
There is no new exclusion option or generic CLI loader.

Goldenset numeric/coupled validation runs in `main()` immediately after argparse,
before Settings loading or handler I/O. The group owns one validator rather than
per-option type factories or a custom parser. Folds require ≥2; counts, row caps,
workers, PCA and maximum note length require ≥1. Abstract truncation and minimum
note length allow zero; omitted optional caps still mean all. Holdout must be
finite in [0, 1), retaining zero as its explicit disable value. Note bounds must
be ordered, and seeds plus repeat offsets must fit the 32-bit RNG range.
Learning fractions require `--learning-curve`, must be nonempty, finite, strictly
increasing in (0, 1], and are parsed once before dispatch. Learning-curve fitting
now receives the advertised `--n-repeats` budget (including the CLI default 5);
it previously ignored that option and used the service default 3. Invalid input
exits with argparse status 2; no source/output mutation or model/provider work.
Raw `build_parser().parse_args()` remains syntactic parsing; semantic command
validation belongs to the sole production dispatcher. Other command groups keep
their own contracts.

Research-feed uses the same pre-Settings validation point: shortlist 1–100,
cards 1–20 and review timeout 1–86,400 seconds, sharing the model's budget types
with direct service calls. Zero/negative/oversized overrides exit 2 before startup.
The handler reuses the dispatcher's Settings instead of loading it a second time.
`research-feed --cached-only` skips app startup and client/classifier setup.
Current cache qualification reads the existing goals config in invocation-local
context, without config creation, dotenv/keyring discovery or background work.
Absent/invalid config and stale source/config are explicit qualification failures;
config-free viewing of already published reports is a separate outcome.
Generation uses existing `startup(background=False)`, so it does not prewarm,
recover server jobs, retrain or rescore unrelated papers. Normal configured model
prerequisites still apply to generation: an enabled classifier with an existing
golden dataset needs a compatible cached artifact, prepared explicitly beforehand.

Research-feed generation co-produces source-bound project proposals in the
existing review response; cached-only projects qualified current reviews without
model work. Each run publishes a new schema-v1 bundle, never rewrites/replays an
old card. Partial failures stay in JSON/Markdown and return CLI status 1, including
failed assessment attempts with a reusable base review. Default dry-run and
explicit idempotent `--queue-zotero` pending-tag consent are unchanged. Runtime
and dependency diagnostics go to stderr; stdout remains one JSON result even
when a model callback prints a warning during a failed partial run.

`predict-feed` no longer accepts unused `--calibration`/`--threshold-strategy`;
its regressor has no such tuning step. `classify` retains its used options.
`classify-llm` resolves the credential environment name from the same config as
its model/endpoint, unless `--api-key-env` explicitly overrides it. A missing
configured credential raises; another provider's environment key is not used.
Provider/schema failure aborts `classify-llm` with the original exception before
CSV predictions, benchmark reports or run logs are written, including when earlier
rows succeeded. Successful summaries use `rows_skipped` (missing title/abstract),
not the former `rows_failed`; provider failures are no longer successful summaries.

`main()` installs the selected project's Settings and pins its resolved root in
handler arguments before dispatch. A `.env` value for `ZOTERO_SUMMARIZER_HOME`
cannot redirect a later handler reload; `serve` passes that same root to its
factory/reload workers through the environment. Nested provider construction
uses the same timeout and model/tuning paths as the command.
Default model/history outputs are `data/models/`; tuning uses
`data/optuna-best-params.json`. Training publishes `<classifier>.zip` with model
and metadata together; run logs report the resolved artifact path (legacy joblib
inputs remain readable). Existing explicit output overrides still work.

Feed commands share bootstrap; tick exclusion lives in the service, not a CLI
PID file. `feeds tick` omission uses the configured daemon batch; `feeds run`
passes None to read all unread rows. Both return nonzero for item/provider errors.
`feeds serve --max-ticks 0` exits before startup, negative counts fail, and daemon
errors propagate instead of entering an automatic retry loop. `feeds run --dry-run`
disables startup background jobs/retraining/rescoring and simulates triage against
the existing RSS pool without refreshing subscriptions or writing decisions.
Hosted setup persists routing before its optional probe; `setup --mode no-llm`
persists a valid ML-only choice that can later be changed in Settings.

`migrate-verdicts-to-zotero` plans from the full verdict snapshot, without the old
5000-row cutoff. Dry-run and apply use the same list; library-only checks, connector
guard, idempotent tag comparison and the single batch backup remain unchanged.

Feedback review stack part 4: weekly local reports run by default inside `feeds serve`
(turn off in Ops → System → Your decisions, or `ZS_FEEDBACK_SCHEDULE_ENABLED=false`).
Reports precede feed ticks. Owned SIGINT/SIGTERM during reporting stop cleanly
after child drain, with no cursor advancement; other failures are logged and retried
hourly without stopping feed ticks; unrelated interruptions propagate.
The prerequisite admitted-root handler/factory pin remains intact. See the
Feedback package README for cap compatibility and conservative recovery rules.

### Local review attempt capture

`verify-deep-review --item-key KEY` uses the production strategy dispatcher,
including map/reduce and the original-source verifier, in read-only/no-Zotero-note
mode. Each explicit CLI attempt writes hash/count diagnostics to
`Settings.data_dir/deep_review_attempts/<random-id>/attempt.json`, including pipeline failures.
Provider/model names, effective config identity, strategy/budget and the selected
PDF fingerprint (when present) identify the new attempt, not a historical replay.
Add `--capture-local` only with explicit local consent to retain sensitive actual
prompts and decoded client-returned values. Originals, generated notes, correction
and verifier events are distinct. The schema labels values as decoded, not raw
HTTP transport. Captures use private directory/file modes, are not uploaded and
contain no serialized provider/client configuration or transport cookies/headers.
Default events contain hashes/counts only. No online accuracy claim follows from
these traces; stage counts are instrumentation, not review-success scores.

Diagnostic CLI source reads reuse the single-component/no-symlink paper-state guard. Admission happens before provider construction. Legacy full_text is explicitly labelled unverified legacy scope; empty sources retain local failure diagnostics. Diagnostic calls disable thinking without changing app routing.

`goldenset analyze-feedback` publishes a local report through the dedicated child;
see [feedback analysis](../services/golden/feedback_analysis/README.md).

Retain original explicit default-no inference consent; use the existing canonical provider verification boundary.

Telegram account/session activation and collection are explicit operations; retained
report viewing does not activate them. There is no Telegram CLI run path: collection
runs only from **Weekly → Telegram** in the UI, and the one-time `telegram-auth`
command is the sole terminal step. The `research-feed run` command is RSS-only. See
[Telegram news](../../docs/features.md#telegram-news). Source and synthetic lifecycle
tests are not live-account acceptance.

`serve`/`verify-deep-review` take the per-paper LLM call width from `services/llm/concurrency.deep_review_sub_concurrency` (no longer `services/_common`).

CLI commands load/save goals.yaml through `services/config_io` (`read_config`, `write_user_config`).

File, JSON-write and timestamp helpers (`atomic_write`, `write_json_atomic`, `now_iso_z`, `connect_sqlite_ro`, …) come from `services/_io`, not `_common`.
