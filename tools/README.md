# tools/ — developer scripts (run via `uv run`, not shipped)

One-off eval / ops scripts. Not imported by the app; Python scripts have module docstrings with usage.
The app's grounding-benchmark CLI is documented with its
[faithbench owner](../zotero_summarizer/services/faithbench/README.md), not in the user feature map.

`tools/create-pr.sh 'Title' /path/to/body.md` is the checked PR publisher: from a
clean committed branch it runs `make check`, non-force pushes the checked commit
to the same branch on `origin`, then invokes `gh pr create` against `main`.
It forwards the two input values literally and returns failures without publishing
past a failed check/push. It never stages, stashes or reverts source. It requires
existing Python/frontend development dependencies, `make`, `git`, and authenticated
`gh`; it does not repair hosted billing. See the canonical
[verification workflow](../CONTRIBUTING.md#check-and-publish).

`tools/serve-iphone.sh` is the `make iphone` launcher: it reads this Mac's tailnet
address and owner login from `tailscale status --json`, refuses unless Tailscale is
connected with HTTPS certificates, maps Tailscale Serve HTTPS:443 to
`127.0.0.1:8000`, runs `serve-mobile` for that exact owner/origin and removes the
mapping on exit. See [remote access](../docs/features.md#remote-access).

Prestige validation and quality-promotion evaluation read model artifacts and
library caches through `Settings.model_dir` (`data/models/`), not a HOME constant.
Prestige validation uses the shared ZIP/legacy-joblib artifact resolver.

| script | what it does |
|---|---|
| `method_validation/` | Explicit offline [support](../docs/features.md#support-comparison), [reading-priority](../docs/features.md#priority-comparison) and [existing-collection](../docs/features.md#collection-comparison) comparisons: native/retained readouts, matched baseline artifacts, private reports. No model loads or default execution. |
| `bench_deep_review.py` | benchmark a deep-review DIGEST model (candidate) vs a strong reference on quality + time + memory, judged blinded/pairwise by a pinned independent LLM judge. `--run-name` persists a versioned, resumable run under `data/deep_review_sweep/`. Run artifacts remain private under `data/`; no benchmark result is implied by this script inventory. |
| `sweep_deep_review.sh` | memory-SAFE driver that runs the bench config matrix one config at a time (Phase 1 cloud budget sweep, Phase 2 local models lightest-first behind a free-phys-%/swap-growth gate). Foreground, single-instance — mirrors `mlx-deep-review.sh`. |
| `mlx-deep-review.sh` | launch the local MLX server (Qwen3.6-35B) foreground with a RAM gate before pointing `deep_review` at it. **Never** run on a loaded box (22 GB weights). |
| `bench_gliner2.py` | **Phase-0 go/no-go for GLiNER2** (Fastino zero-shot encoder, `--extra entities`) BEFORE any product wiring: `--probes` selects `type` (0a: paper-type classification vs `gold_v1`, baseline = LLM type accuracy from `bench_paper_quality.py`), `ner` (0b: disease NER; `--ner-dataset bc5cdr` streams the real BC5CDR test set, the inline fixture is a wiring floor only), `params` (0c: `extract_json` of the 6 `PaperParameters` fields on the gold abstracts + an abstention check — persists `params_encoder.jsonl` for the agreement join). Leaf tool (no product import). `--selfcheck` validates the logic with no model download. |
| `_gliner2_lib.py` | model-free pure graders (stats, NER set-F1, PaperParameters parse/agreement) shared by `bench_gliner2` + the two LLM baselines so both sides score with the SAME grader. stdlib only; unit-checked by `bench_gliner2 --selfcheck`. |
| `bench_llm_ner.py` | the LLM 'against what' for `bench_gliner2` 0b: hosted-LLM (caller-configured endpoint) zero-shot disease NER on the SAME BC5CDR sentences + SAME grader — the 205M-encoder-vs-LLM head-to-head. Requires `--base-url`, `--model`, and the key named by `--key-env` (default `CUSTOM_API_KEY`). |
| `bench_llm_params.py` | the LLM baseline + agreement scorer for `bench_gliner2` 0c: runs the SAME 6-field schema through a hosted LLM (caller-configured endpoint) on the same gold abstracts, joins `params_encoder.jsonl`, reports per-field presence/value agreement + encoder over-emission + abstention (no independent params gold exists → agreement-with-the-incumbent-LLM is the decision metric). Requires `--base-url`, `--model`, and the key named by `--key-env` (default `CUSTOM_API_KEY`). |
| `export_model_journal.py` | Read-only join of [local model decisions](../zotero_summarizer/model_journal.md) to explicit owner labels; writes a new private CSV. |
| `review_quality_report.py` | `make review-quality [DAYS=14]` (or `uv run python tools/review_quality_report.py --project-root PATH --days N`): read-only daily monitor of deep-review quality from `deep_reviews.json`, the [model journal](../zotero_summarizer/model_journal.md) and the provider `max_tokens` in `goals.yaml`; the project is `ZOTERO_SUMMARIZER_HOME`, else this checkout. Table 1, per day and arm (`provider/whole` = whole body, `provider/window` = capped text window, `provider/nowin` = no window recorded; one review per paper, feed key preferred): reviews, D / graded, reviews with `text_window.cap` < `body` (cut) and how many of them have no `text_window.note` (partly-read marker), median `coverage_applicable`, reviews with an X-vs-X metric (same definition as the parsing audit), median seconds per review. Table 2, per day and provider (journal, UTC day of call end): calls, seconds, runaway calls/seconds (`tokens_out` > the provider's `max_tokens`), numeric-preflight and other verifier rejections. Alerts (always exit 0): D share ≥ 5 pp above the pooled prior 7 days (per arm and `ALL`; needs ≥ 5 graded in the day, ≥ 10 in the baseline), any cut review without a marker, runaway > 10% of a provider's call seconds. No pipeline stage writes the marker yet, so every cut review alerts until one does. Stdout is private. |
| `review_failures_report.py` | `uv run python tools/review_failures_report.py --project-root PATH`: reads the triage DB without migrating it. Prints stored-row counts by failure kind and field, then the latest rejected fragments and missing numeric literals per row. Treat stdout as private review content. |
| `interleave_report.py` | `uv run python tools/interleave_report.py --project-root PATH`: read-only report for Today `interleave_v1`. Uses the shared triage read-only opener in tuple-row mode and the first logged card display per paper, then its current explicit verdict if saved after display. Counts wanted and unwanted separately; `both` (shared or undrafted) and `none` (no ranker credited) are counted but excluded from sign tests. Warns if more than 20% of shown pending cards across visits are `none`. Older logs may include A/B credit even when the orders matched. Stdout is private. |
| `eval_goal_embedder.py` | offline eval of the goal-similarity embedder. |
| `eval_slate_blend.py` | offline eval of the Today-slate ranking blend. |
| `eval_temporal_objective.py` | offline eval of the temporal-split training objective; reuses production's aligned training matrix and train-only engagement-column rebuild for shuffled folds and both temporal objectives. |
| `eval_quality_promote.py` | offline eval of the quality→must_read promotion (`rank_blend.promote_band`) against firewalled user verdicts — precision + flooding per (goal, relevance) floor. Gates the `quality_promote` flip. |
| `eval_reading_policy.py` | offline 17-paper, user-labelled gate for the conservative reading cap: before/after read rate, full-read precision, idea rescue, and zero high-friction/weak-evidence full reads. Uses `reading_policy_fixture_v2.json`, captured from matching real cache entries with unchanged human annotations; `--check` retains the original thresholds. The legacy capture lacks full-text basis/targets and therefore cannot certify the current full-read gate; human scientific acceptance is unclaimed. |
| `eval_research_feed.py` | honest Research Intelligence acceptance gate: 30-paper fixture currently lacks frozen pre-human machine/review inputs, so production inclusion, artifact, project-use and review-time metrics are `null`/unscorable (nonzero exit), not invented 0/100% scores. Frozen machine projections, when supplied, rank by score/confidence/title; separate 17-paper reading-policy agreement is labelled diagnostic only. |
| `validate_prestige_upgrade.py` | sanity-check the OpenAlex prestige enrichment. |
| `precommit/` | the repo's custom pre-commit checks (LOC cap, layering, README freshness, dead-code, AI-slop). |

Run model-loading benchmarks foreground, single-instance and explicitly supervised,
with memory headroom and bounded work. Keep input identities, exact model/environment,
raw receipts and rejected alternatives under `data/`; static or synthetic checks are
not evidence of a real-data win. The script's current `--help` owns its arguments.

Reading-policy v1 remains unchanged as historical data and a negative regression:
its bare `relevant=true` cells do not establish assessed goal evidence. V2 captures
all policy-consumed inputs from all 17 matching legacy reviews, including unknowns,
with source timestamps and cache/annotation SHA-256 hashes. It uses no new model
calls and never derives input signals from expected labels. The compact projection
was historically checked against full cache entries for identical actions, flags and metrics.
Paper-quality benchmark reports keep nullable coverage unscored, with explicit
scored/unknown counts; unknown is not coerced into numeric error zero.
The reading fixture lacks recorded digest source basis and exact targets; missing provenance now
withholds full reads, so its `--check` cannot certify the current policy. This is
not a new measured read-precision/idea-rescue result.
Research-feed action agreement reads the same v2 snapshot; its separate inclusion
oracle leakage and incomplete acceptance criteria remain tracked as A163.

`eval_prompt_variant.py` compares existing faithbench reports without model work.
An unmeasured (`null`) trap rate blocks comparison, even if another QA condition
has a measured rate; missing safety evidence is never treated as zero or dropped.

Published benchmarks do not assume a private deployment or served-model alias.
Pass exact model IDs supported by your own endpoint: `bench_llm_ner.py` and
`bench_llm_params.py` require `--base-url` and `--model`; `bench_openreview_judge.py`
requires `--judge-model` even for cache reports; `eval_chunking.py` requires it only
with `--faithfulness`. `eval_small_models.py` requires `--models` and reads
`CUSTOM_BASE_URL`; `bench_search_relevance.py --judges MODEL_ID [MODEL_ID ...]`
selects existing label caches without contacting a model.

The sweep requires `PAPERS`, `REF_PROVIDER`, and `REF_MODEL`. Its default is the
remote budget phase only. Local phases (`PHASES=2` or `both`) additionally require
explicit `CANDIDATES` and `CANDIDATE_PROVIDER`; no local model is selected implicitly.
Provider names refer to caller-owned saved configuration; this does not rename it.

Original frozen weekly replay/source is retained with its original three-argument cohort ordering contract. Existing source helpers use their canonical number/summary names and the production caller supplies its existing cohort IDs. No new grader, labels, ranking formula or real-data claim is designed.

Packaging retains the original non-shipped `tools.method_validation.client` transport and `practitioner.run_diagnostic` RSS driver with unchanged source and synthetic tests. These require explicit invocation; no app defaults, live inference, data collection, portable-path fixes or scientific acceptance are added. Existing pinned local test dependencies remain for review.
