# models — Pydantic contract (config + API shapes)

Lean deep-review `lean_max_text_chars` is a cost ceiling (28,000 by default), not a fixed selection size when the provider declares `num_ctx`. `QualityEval` keeps the scientific letter separate from model self-grading: an insufficient assessment has an empty `grade` and `uncertain` band, with nullable `assessed_total` (checklist size) and `read_fraction` (rubric window share). A partial read can retain `not_assessed` per item. `QualityEval.overstatement_check` and `shadow_claim_check` record `ok` or `failed` independently of the grade; `null` means no outcome was recorded (including legacy reviews and checks not run).

`quality_gate.mode` is a validated operational setting: `mark` (default) or `hide`.
Override it with `ZS_QUALITY_GATE_MODE`; `quality_review.auto_quality_hide_bands`
only contributes to the gate for grade C. The mode does not change review identity.

`quality_review.failure_retry_hours` defaults to 6 and controls when background
reviews can retry a matching source rejection. `0` disables cooldown; the
per-paper Generate action does not consult it.

`digest_generation.py` owns generation-only base/feed/Interpretation response DTOs.
They require every existing base review field explicitly except caller-owned
`basis`, so legacy empty/neutral storage defaults cannot masquerade as generated
methods, findings, referee scores or other requested content. Reading action is an
enum and friction is non-null; legitimate explicit empty/null values remain valid.
Inherited conditional/optional-sidecar validation remains intact.
Stored `PaperDigest`, `FeedDigestResponse` and `InterpretationDigest` keep their
legacy defaults; generation types are module-local contracts, not new stored rows
or root-package API exports.

Telegram adds `TelegramTarget`, `TelegramSourceSettings`, explicit Telegram-only
provider/model selection and bounded limits to `ResearchProfile`. Existing
`TelegramPost` v1 stays unchanged (v2 also carries optional `fwd_from`/`reply_to_id`; `TelegramMessage.sender_id` is an optional numeric id). `telegram_discussion.py` owns strict immutable
conversation originals, peer/message/thread identities, coverage, and source-cited
semantic topic/assertion response shapes. Context membership is separate from
canonical message evidence, so selected group/thread overlaps are not independent
corroboration. Optional `post_window` records broadcast selection independently of
replies; `attempted` distinguishes refused work from later unattempted posts.
Absent additive coverage/reply-scope fields preserve historical v2 hashes.
`reply_peer_is_current` records scope without retaining an external private peer;
unknown scope stays unresolved. No account identity, SDK access hash or credential
field is admitted. The topic/assertion shapes only validate retained v2 bundles; new
runs no longer generate them (`telegram_generation.py` was retired with the conversations path).

`interpretation.py` defines the opt-in experiment's strict scientific item and
typed response schema. Pydantic `SkipValidation` delays only optional transport
validation until independent base acceptance; malformed sidecars are retained,
then explicitly rejected, not defaulted away. Base fields remain validated.
Ordinary `PaperDigest` fields/defaults are unchanged. Origin, source associations
and verification state are caller-owned, never model claims.

Every request/response body and the `goals.yaml` schema. Split by group; the
package `__init__` re-exports everything, so `from zotero_summarizer.models
import X` works unchanged.

```
config.py ──GoalsConfig──> api.py (AppState)
triage.py ──(domain)        all three ──*──> __init__.py  ──>  from ...models import X
```

| file | holds |
|---|---|
| `config.py` | `goals.yaml` schema: `GoalsConfig` + `LLMConfig`/`CorpusConfig`/`ClassifierGateConfig`/… (imports `PrestigeConfig`/`OpenReviewConfig` from `enrichment_config.py`) **`USER_KNOBS`** names the four operational fields (`quality_review.fleet_papers`/`calls_per_paper`, `feeds.backfill_days`/`max_pages_per_feed`) that Settings edits; `write_user_config` persists just those, only when non-default. **`USER_OWNED_KEYS`** is the allowlist of human-authored keys (research intent + the LLM connection + `university_access`) that `services/_common.write_user_config` persists to `goals.yaml`; every OTHER section is a validated code default, overridable via `ZS_*` env (`services/config_overrides`, see `docs/overrides.md`) — so `goals.yaml` stays intent-only and old files with technical sections still load. `ClassifierGateConfig` defaults to `enabled: true` / `model_name: lightgbm` (PROVISIONAL, cold-start safe — the gate no-ops without a golden CSV). Migrates a legacy flat `llm:` block into `llm_routing` when the latter is absent. `CorpusConfig` carries the hybrid Library-search knobs (`bm25_enabled`/`reranker_enabled`/`reranker_model`, all local); `PrestigeConfig` carries the cold-start author-reputation prior (`cold_start_author_lift`/`cold_start_max_lift`/`cold_start_gamma`) — a capped, raise-only fallback to authors' field-normalized standing before a paper has its own citation percentile. `PrestigeConfig.enabled` now defaults **on** (OpenAlex is keyless + cached + fails soft to neutral); `ZS_OFFLINE` forces it off in `services/_common.read_config` and `ZS_PRESTIGE_ENABLED=0` opts out. `QualityReviewConfig.context_window_tokens` (default 256 000, #136) sizes the whole-paper window of REMOTE providers (`services/library/_paper_body.text_cap`); `max_text_chars` stays the local-tier cap and the remote floor. `QualityReviewConfig.shadow_claim_check`/`claim_check_model` gate the Phase-A MiniCheck encoder shadow (off by default; needs the optional `minicheck` dep). `QualityReviewConfig` also carries the **tier-aware deep-review cost** knobs (`self_consistency_runs`/`lean_self_consistency_runs`/`lean_max_text_chars`/`batch_goal_summaries`) — a provider flagged `lean_deep_review` (e.g. ollama, prefill-bound) uses the cheaper `lean_*` caps + one batched goal-summary call, while every other provider (incl. MLX — loopback but fast) uses the full settings. The tier is keyed on the provider's `lean_deep_review` flag, NOT `is_local` (loopback ≠ lean). `QualityReviewConfig.prewarm_on_startup_k` (default 5, `0` disables; env override `ZS_DEEP_REVIEW_PREWARM_K`) drives the **launch-time deep-review prewarm** (`services/library/deep_review_prewarm.py`). `QualityReviewConfig.render_on_tick_k` (default 3, `0` disables; env `ZS_QUALITY_REVIEW_RENDER_ON_TICK_K`) is how many TOP Today feed papers also get the full heavy paper RENDER per daemon tick (`services/triage/feeds/_tick._auto_render_slate`; built from the cached in-place review + cached PDF, no extra LLM; presentation HTML, audit JSON and figures only, no automatic Markdown sidecar). `QualityReviewConfig.quality_band_primary` (default off; env override `ZS_QUALITY_BAND_PRIMARY`) flips the order-time quality lift from grade-only (the shipped default) to band-primary — a Phase-2-measured arm read by the shared `services/_common.band_primary_enabled` and applied via `model/rank_blend.quality_bonus`. `QualityReviewConfig.self_verification` (default on) gates the second-pass over-claim check on critical met items; `use_docling` (default off, optional `docling` dep) swaps the fitz PDF path for structured tables + figure captions. `review_web_articles` (default **on**) renders a web article (blog/Substack/news with HTML full text but no PDF) to a PDF so the fleet can review it for RELEVANCE only — the review routes it to the `NON_PAPER` type (no scientific A–D grade; see `services/library/paper_type`/`quality_eval`) via the `web_article` acquire flag (`_pdf_acquire`'s web-article rung; needs the `browser` extra). `max_pdf_bytes` defaults to **50 MB** (`QualityReviewConfig` + `FullTextRefineConfig`) — figure-heavy clinical/Nature PDFs run >20 MB. `RecoverAbstractConfig` (default ON: `goal_sim_threshold` 0.45, `max_per_tick` 3, `min_abstract_chars` 120) drives the daemon's **acquire-before-score rescue** — a gate-rejected, abstract-less, high-goal item (prestige-journal RSS ships no real abstract) gets its full text fetched + re-scored before the verdict stands (see `services/triage/README.md`). `UniversityAccessConfig` (off by default) configures the review fleet's **browser** PDF fetch for non-arXiv/paywalled papers: `enabled`, optional `ezproxy_prefix` (blank = SSO/OpenAthens, the persisted session carries access), `login_url`, `browser_profile_dir` (blank = `data/browser_profile` via Settings), `headless`, `fetch_timeout_secs`, `cookie_browser` (reuse an existing browser's session via `browser-cookie3` — chrome/firefox/edge/brave; Safari is unreadable on macOS 15+/26), and `browser_channel` (default `chrome`: drive the REAL Chrome binary so its fingerprint matches the injected `cf_clearance` and aggressive Cloudflare publishers like Nature/npj accept it; `""` = bundled chromium) — needs the optional `browser` extra (patchright + browser-cookie3). `access_config.validate_choice` is the single strip/lower/allowed-set validator for `config.py` and `access_config.py`. |
| `enrichment_config.py` | `PrestigeConfig` (OpenAlex author/venue prestige — cold-start author-reputation prior `cold_start_author_lift`/`cold_start_max_lift`/`cold_start_gamma`; `enabled` defaults **on**, `ZS_OFFLINE` forces off, `ZS_PRESTIGE_ENABLED=0` opts out) + `OpenReviewConfig` (authenticated OpenReview peer-review SEARCH source: `venues`/`year_min`; creds are `OPENREVIEW_USERNAME`/`OPENREVIEW_PASSWORD` env, read at point-of-use by `integrations/openreview.py`, never this config; SIGNAL-ONLY — surfaces a `services/search` display chip, never a rank input; `ZS_OFFLINE` also forces it off). Split from `config.py` for the 500-LOC limit; re-exported via `models.config` |
| `config.py:TodayConfig` | Validates `today.ranker` in `goals.yaml`: `goal_cos_v1` (default), `goal_lib_v1`, `composite_v1`, or `interleave_v1`. `ZS_TODAY_RANKER` wins at startup. The config writer keeps the hand-authored section, not the env override. |
| `config.py:EvidencePassConfig` | `evidence_pass` controls the optional Today PDF evidence worker. `enabled`, `allow_cloud` and `allow_non_public_sources` default off (the last lets Jev read text from library-session PDFs, never the PDF file); defaults are 60 papers/run, 300 papers/local day, $1 reserved/day and a 90-second paper deadline. Independent of deep-review checklist settings. |
| `access_config.py` | `UniversityAccessConfig`: optional persistent-browser/EZproxy settings, imported and re-exported by `config.py` |
| `feeds_config.py` | `FeedsConfig` — the `feeds.*` daemon section (tick cadence `daemon_tick_seconds`/`daemon_batch_size`, RSS refresh rotation `max_feeds_per_pass`/`backfill_days` (7)/`max_pages_per_feed` (10)/`per_feed_timeout_secs`; the retired `max_new_items_per_feed` key is ignored, read-marking `mark_processed_as_read` + `zotero_read_sync` (the Zotero unread-badge reconciler, default on), dedup toggles (`dedup_against_processed=None` follows `dedup_against_library`), outcome cadence, daily-selection scheduling, `inbox_collection_name`, `exclude_feeds`). System-owned, so every scalar auto-derives a `ZS_FEEDS_*` override — before this section, `feeds.*` was raw-dict passthrough that `GoalsConfig` silently dropped from goals.yaml, making the knobs unsettable. Split from `config.py` for the 500-LOC limit; re-exported via `models.config` |
| `providers.py` | per-stage LLM routing: `ProviderConfig`/`ProviderType`, `StageModelConfig`, `LLMRoutingConfig`, `resolve_stage()` (stage → effective provider+model, inheriting `default`). `ProviderConfig.is_local` flags loopback endpoints (→ serial triage concurrency); `ProviderConfig.lean_deep_review` opts a provider into the cheaper deep-review tier (independent of `is_local` — set on ollama, left False on MLX); `ProviderConfig.max_sub_concurrency` caps how many deep-review SUB-calls (rubric samples / per-goal summaries) fan out in parallel on a remote provider (`None` → fall back to `TRIAGE_JOB_CONCURRENCY`; ignored for local providers, which stay serial). `ProviderConfig.temperature` (default `0.0`, the previously-hardcoded deterministic-triage value) is threaded into the openai-path `build_llm`; the native Anthropic adapter ignores it (Opus rejects the param). `ProviderConfig.thinking_effort` (`off`/`low`/`medium`/`high`, default `None` = leave untouched) is translated per backend dialect by `services/llm/thinking.py` (anthropic → thinking budget; plain OpenAI → `reasoning_effort`; vLLM/qwen `chat_template_kwargs` → `enable_thinking` on/off — graded collapses there). `ProviderConfig.thinking_on` (computed: `thinking_effort != "off"`) is what the deep-review DIGEST reads to decide `enable_thinking` — the digest reasons by default (measured NEEDED) and a provider set to `thinking_effort: off` opts it out, with no separate toggle. `ProviderConfig.num_ctx` (default `None`) auto-derives for LOCAL providers in `services/_common._derive_local_num_ctx` (`max_text_chars/4 + max_tokens` ×1.25 headroom — ollama's own ~2–4k default silently truncates a long deep-review prompt) and is forwarded as `extra_body.num_ctx`; remote providers stay `None` (they size their own window). `ProviderConfig.keep_alive` (default `None` = off) is the ollama warm-hold (seconds a LOCAL model stays loaded after a call); a LATENCY knob, not correctness, so it is OFF by default and NOT auto-derived (pinning a model resident grows steady-state RAM — unsafe on a memory-constrained Mac), forwarded as `extra_body.keep_alive` only when set explicitly (PROVISIONAL, GAP §G6). `ProviderConfig.structured_output` (default `False`) opts a provider into decoder-level JSON (`response_format json_schema strict`) for the digest — MEASURED trade-off (forces enum/range + reasoning survives, but completeness drops 1.00→0.62 and needs a roomy `max_tokens`); enable only after checking the actual model's output contract and completeness. Pure data + lookups — no env reads, no client building. |
| `triage.py` | `SummarizeRequest/Response`, `TriageResult/Dimensions`, `QualityReview`, `PaperParameters` (verbatim full-text dataset/baseline/sample/metric/architecture/validation extraction), `PaperDigest` (the single `read|skim|skip` action plus targets, time, original value, optional parameters, and grounded low/moderate/high writing friction; raw model actions remain unchanged and the service policy owns caps; old rows retain unknown friction), `GoalSummary` (grounded per-goal evidence), `QualityEval` (reference-free checklist/band, nullable coverage fraction when unassessed/inapplicable, evidence, flags, agreement and optional MiniCheck shadow), `ProposedVerdict` (deterministic display-only priority suggestion with optional per-review freshness metadata), batch/corpus/calibration models The `triage_dimension_overrides` table exists only in the schema; no model or repository writer uses it. |
| `research_feed.py` | Source-neutral candidate/triage/profile/engineering-card contracts, controlled topic/project-use literals, and absolute HTTP(S) artifact validation. `triage.MethodAndCode` is the optional exact-source-URL method/artifact block carried by summaries. |
| `api.py` | HTTP request/response + write-path models (`*Request/*Response`, `AppState`, Zotero/pending shapes); health includes the additive `local_model_device` policy (`auto` or `cpu`) |
| `setup.py` | the FROZEN `/api/setup/*` contract: `SetupStatusResponse` separates saved `configured` state from operational `ready` health (+ nested `ConfigStatus`/`LlmStatus`/`PathStatus`/`PathEntry`/`ZoteroStatus`/`ClassifierStatus` + a `subsystems: list[SubsystemStatus]` runtime-readiness array, additive — a not-ready entry names the down subsystem + reason without affecting the top-level `ready`), `DetectedZoteroDir`/`DetectZoteroResponse`, `UpdatePathsRequest`/`UpdatePathsResponse`, `ValidateConfigRequest`/`ValidateConfigResponse` (+ `FieldError`/`ConnectionResult`). SECURITY: `api_key_env` is only ever an env-var NAME; key presence is the BOOL `api_key_present` — no model here carries a secret value |
| `__init__.py` | re-exports all of the above (the public `models` surface) |

`PaperDigest` skip normalization clears targets/original-only value without adding
omitted keys to `model_fields_set`. Explicit empty inputs retain their presence;
new-generation admission remains separate from legacy-compatible defaults.
Intentional later assignment still has ordinary Pydantic tracking; this metadata
is not authentication of an original raw response.

`ProviderConfig.deep_review_context_window_tokens` is an optional per-provider
input-token window that enables whole-body non-lean deep review, including a
loopback OpenAI-compatible gateway. The explicit value participates in review
identity, so changing it can make saved reviews outdated; when unset, legacy
review fingerprints are preserved. Prompt/output reserves are subtracted before
budgeting paper text. This is a review text budget, not a transport
classification or a runtime model-load claim.

`ProviderConfig.capabilities` is an optional declared set (`text`,
`native_json_schema`), intersected with enabled adapter paths; omission preserves
legacy text support without asserting optional support. Loopback detection is
central and DNS-free: localhost and its reserved subdomains, numeric IPv4
shorthand, all IPv4 127/8, IPv6 loopback and IPv4-mapped IPv6 loopbacks use the
same rule for both adapters. Unspecified addresses remain
local; remote/private non-loopback literals remain unchanged. No DNS is consulted. `ConnectionResult` distinguishes `listed`, declared
`capable`, `observed_operational`, `hardware_safe` and `reason_code`; unknown is
not false or Ready. No ResourceEnvelope is fabricated from these declarations.

`ResolvedStage.fingerprint()` is the shared opaque identity of effective stage,
provider settings and model. It reads no environment/keyring credential values.
The derived stage schema accepts only stage/provider/model; arbitrary extra fields
(including removed per-stage requirement inputs) raise validation errors instead
of disappearing before credential/transport admission. No legacy requirement
property/method or second capability policy is restored. Known-field serialized
bytes and fingerprint inputs are unchanged.
Consent and runtime cache admission use the same definition; callers can bind
`resolve_stage_client(expected_identity=...)` to their expected processing
snapshot instead of treating current metadata as proof about an opaque client.

`connections.py` defines strict non-secret task commands: UUID receipt identities,
exact protocol/base/auth approval, model/impact confirmation and unique explicit
`targets` (`default`, `feed`, `backlog`, `deep_review`, `deep_review_fallback`; default-only for older clients).
The optional saved fallback requires both a registered provider and a model; it is
not a routable stage or part of review identity. Crossed-route corrections remain limited to previous-complete-pair/new-default
(never keep-unverified). Saved-default and explicitly selected-task test commands
are separate; task tests reject empty/duplicate/Telegram stages. Separately scoped credential
replacement. `auth=new` establishes a generated slot via a separate explicit
credential write, not a secret in registration. Credential commands may bind the
current connection receipt, including a first-config draft. Names/slots are
app-owned, not user inputs.
`ProviderConfig.auth_mode` defaults to legacy (omitted from legacy serialization to
preserve fingerprints); explicit `none` forbids secret resolution/auth headers.
`LlmStatus.auth_required=false` distinguishes no-auth configuration from a claimed
stored key; auth_status/reachability distinguish unknown/needs-approval from absent
keys, unreachable endpoints and operational evidence. No schema change/migration or provider rename is performed.

`GoalsConfig.llm_enabled` and `GoalsConfig.review_depth` (`thorough` default / `fast`, Settings → Review depth), `checklist_engine` (`off` default / `local` / `cloud`) and `checklist_local_url` (Settings → Checklist engine) and `topic_filing_enabled` (default `true`: a newly Added paper is also filed into the topic leaves that engine picks) are user-owned. `QualityEval.jev` is the optional per-review engine audit (engine, pinned model, per-item P / band / decided_by / confirmed segment; `status: unavailable` when the engine was on but unusable). `LlmStatus.enabled=false` is the
deliberate ML-only state, not an unreachable-provider error.

**Boundaries:** depends only on `pydantic` + `domain`. Nothing here imports
`services/`/`storage/`/`api/`.

`CorpusItem.doi` defaults to an empty string for older imports. It carries
identity metadata independently of title/abstract embedding content, enabling
self-exclusion when the same paper appears under another title.

`ResearchEngineeringCard.worth_reading` includes `unknown` for a withheld reading
decision. It is distinct from an assessed `skip`; existing `evidence_gaps` carries
the policy's reason without a second confidence/action field.

`ResearchProfile` admits schema version 1 only. Its strict integer shortlist/card
types are also used by `research_feed.parse_run_budgets` at CLI/service entry:
shortlist 1–100, cards 1–20, source rows 1–5,000 and wait timeout 1–86,400 seconds.
Only omitted shortlist/card overrides use profile defaults; zero is not omission.

`FeedReviewContext` selects same-response `FeedDigestResponse` explicitly. Typed
project proposals require mechanism/component/change/experiment and original
quotes; reproduction/impact remain nullable. Cards add assessment/evidence and
unverified-origin fields without changing saved v1 report keys or rewriting old
JSON. Unknown/absent assessment evidence spans remain null in cards as in the
producer/qualifier; they do not discard a paper or valid neighboring proposals.
Legacy numeric impact zero is not evidence of measured zero benefit. The feed
context/assessment/response types are also exported through the package facade.
Blank unknown quotes normalize to empty evidence, retaining valid neighbors.

`MIN_MAP_CHUNK_CHARS` is the shared 1000-character validation/recovery floor; the 8000-character default is unchanged.

Live refinement passes `preserve_method_artifact_literals` through Pydantic validation
context so source admission sees the original nonempty artifact strings, including
surrounding whitespace. Normal decoding without that context retains legacy whitespace
cleanup; saved summaries are not revalidated against source membership.

The private corpus-prefilter provenance marker supports the optional practitioner diagnostic; it is not an LLM/public JSON field.

`SystemMirrorRequest` is the closed system-history origin for composite notes and
verdict mirrors. Its frozen source-specific intent binds the lookup key, current
revision/content and native target; verdicts retain both the invocation lookup
and selected source-row identity plus stored provenance. The canonical verdict
HTML/marker/glyph definition lives beside these payload models so generation and
storage admission share identical bytes without a storage-to-service dependency.
Nullable historical/tombstone comments remain null in that intent, while the
native clear-note presentation is empty; normalization does not rewrite provenance.
Verdict effects admit only owned verdict-note payloads or normalized reading-label
deltas. These are delivery receipts, never Pending approval or observed scientific
truth. The former internal note-only request name is removed without an alias.

`setup.py` also owns the closed internal `SetupLoadApprovalPolicy`, `LoadPolicyIdentity` and `EffectiveLoadEnvelope` file contracts. Strict integers exclude booleans/coercions; exact runtime identity/envelope matching remains service-owned. These add no public setup request fields.
