# services/triage/daily_select — the Today slate

Assembles the daily "Today" slate. `GET /api/daily` uses the analyzed policy
below; the legacy policy reads scored rows, normalizes them to candidates, then
greedily allocates K slots across roles (model / surprise / diversity) so the
slate isn't all one flavor. The slate never reads `gate_rejected` rows: the
former `audit` role (random gate-rejected spot-check, day-stable RNG) was
removed entirely — it degenerated into an endless one-at-a-time stream when
the primary pool emptied. Rejected-paper inspection remains an explicit Feed
Review task (`services/library/review.list_by_state`), not automatic Today work.

**Analyzed policy (`policy="analyzed"`, used by `/api/daily`).** `_analyzed`
takes `ranked_unhandled_candidates` (the same trash/handled/dedup pool, ranked by
the control blend, no old-row fallback) and keeps only candidates whose review
(current **or** outdated-but-valid, via `deep_review.usable_reviews`; an outdated
review is badged, not dropped; only outdated reasons that keep the PDF bytes count — `pdf_changed`/`source_unresolved` stay out, via `review_eligibility.same_pdf_entry`) passes `_recommendation.recommendation`: usable digest, not `needs_pdf`,
quality assessed (`full_text` with the shared effective grade, or `non_paper`), and a reading priority other than
`dont_read`. `quality_gate.mode=mark` (default) adds `recommendation.quality_flag`
(`grade`, `band`) without changing priority or eligibility. When a D is displayed,
its chip links to this reason in the card’s selection details. Usable review
observations forward the stored window (`body`, `cap`, `whole_body`) and a
nonstandard digest basis for display only, including retained member refreshes.
In `hide` mode the
same rule excludes D or (C and `flag`) by default, not A/B with `flag`. The
standing-goal board is **not** a check (badge only: AUC 0.50 against owner verdicts,
`data/perf-20261107/speed/goal-gate.md`). The first failing
check is the `reason`. Order: `propose_verdict` priority, `quality_bonus` of the
independent grade (`composite_v1` only), rank key (see **Today ranker**), newest, row id; up to `K`; empty is valid. No roles,
quotas or interleave. `consumption` maps the effective read decision to
original / selected_parts / brief. Eligibility is not Add eligibility. Today
preparation (`services/triage/today_preparation`) uses the same pool and function.
Library policy imports are deferred until a review is evaluated; importing feed
selection does not initialize the review fleet and its own feed consumers.

**Browse snapshot.** `overflow` contains analyzed papers outside the first K;
`unreviewed` contains candidates without a usable review (no current review or
full text unavailable), in rank/newest/id order. Both carry full `SlatePaper`s.
They do not consume active member slots. Only one normalized title is shown,
with analyzed copies taking precedence. Same-PDF outdated reviews still carry
`review_freshness` and a Regenerate link. `funnel` distinguishes the ranked pool
before title dedup, quality-screen exclusions, displayable rows, and older
unhandled rows. The older window is opt-in and does not run exploration.
Positions and local-day age are fixed at selection. Browsing does not trigger a
review or hosted model call; the opt-in ranker can fill a local vector cache.

**Today ranker (`_goal_rank`, ranker id `goal_cos_v1`, default).** Evidence
(`data/perf-20261107/signal-lab/signal-lab.md`): within-day AUC on the owner's Today
decisions is 0.635 for goal cosine vs 0.574 for the composite; pilot Spearman 0.83 vs
0.72; metadata/quality terms added nothing. So the analyzed slate's rank key is the
EXISTING `rank_blend.blend_scores` with `goal_weight=1.0`, no prestige term: the
min-max of the stored `goal_sim` (max of `aux_context.goal_sims`). No new model. A row
without `goal_sim` ranks below every evidenced row; a pool with none falls back to
composite order. Final Today order = `(propose_verdict band, goal_cos key, newest, id)`:

| layer | on Today | why |
|---|---|---|
| band (must/should/could from `propose_verdict`) | **kept**, primary | the visible card verdict from the full-text review; ordering against it would contradict the label |
| `quality_bonus` (grade nudge) | **dropped** under `goal_cos_v1` | hand-set magnitudes never measured; quality already shapes the band; no measured lift |
| `promote_band` | not on Today | Library queue only |
| composite / prestige | not in the key | no signal beyond goal cosine |

`composite_v1` restores the previous order (relevance×goal×prestige blend +
quality bonus). `runtime.today_ranker` reads the startup choice: `ZS_TODAY_RANKER`,
then `today.ranker` in `goals.yaml`, then `goal_cos_v1`. Config and slate assembly
share the stable IDs in `today_ranker_modes.py`. The ranker is outside review
identity; its id is stamped on every `today_exposure` line (schema 2).
**Team-draft interleaving vs composite: OFF.** `_assemble_interleaved` merges two
*legacy* role slates and `interleave_log`/`tools/eval_interleave.py` hard-code the arms
`a0`=control / `a2`=quality-first; this is separate from the pending-card comparison below.
`selection_evidence.rank.basis` is `goal_cos` for this ranker.

**Opt-in `goal_lib_v1` (`_library_rank`).** Within the current pool, sum the population
z-scores of the `goal_cos_v1` key and the mean of up to five nearest MiniLM saved-paper
cosines. Only library entries created before the scoring day qualify. Drop matching
nonempty DOIs/titles and cosines ≥ 0.97. Missing library scores contribute zero after
standardization. The existing analyzed and reading-priority tiers and tie-breakers
are unchanged; when the library signal is entirely missing the order is goal-only.
The blend sets `selection_evidence.rank.basis=goal_lib` without surfacing its key.

**Opt-in `interleave_v1`.** Keep the `goal_cos_v1` analyzed tiers, exploration and
pending membership. Rank that same deduped pending shelf by both goal cosine (A)
and the saved-paper blend (B), scored against the full cohort. In each round a
coin seeded by local day and slate ID chooses who drafts first. Both take their
best remaining item. A shared first choice in a round is logged as `both` without
changing the draft order. If no candidate has a library score or both shelf orders
match, use A's order and log every pending card as `none`. In a competitive draft,
a card without a library score is `none` if its rank didn't move, unless it was a
shared pick. Attribution stays private; the API payload shape is unchanged.

`selection_evidence.rank.goal` (when `goal_sims` exists) is the goal text with the
highest cosine (`_goal_match.best_goal_text` over `parse_goal_sims`, the one `aux_context.goal_sims` parser that `row_goal_sim` also uses; candidate key `goal_text`): display only for the card's
“Close to your goal “…”” line, never a ranking input; absent when the signal is unavailable.

**Exploration (`_exploration`, analyzed policy only).** Up to `ZS_TODAY_EXPLORATION_SLOTS`
(0–2, default 2) analyzed papers per local day are added from just below the bar and
shown as `role="exploration"` ("Random check"), giving unbiased calibration data. Pool:
in `hide` mode only, `quality_excluded` with quality band `flag` and grade other
than D (under defaults, C). This is a labeled calibration exception, not admission
to the ranked pool. Pick order is the
rendezvous hash of `(day, stable key)`; position is seeded by `(day, item id)`. Guards:
items already shown today (`today_exposure.explored_today`) count toward the day limit
and stay while unhandled; cards fill free slots, or displace only the lowest-ranked
eligible card when it is not `must_read`, else the slot is dropped; the slate never
exceeds `K`. Eligible `pool_size` is unchanged. Selection and results are logged by
`services/triage/today_exposure`.

Analyzed Today treats a full-text quality result without a letter as `quality_not_assessed`, not as a low grade or hide flag. Explicit non-paper relevance reviews remain eligible without a scientific letter.

The legacy allocator (default `policy="legacy"`) still serves the render tick; the
browser separately retains its bounded shortlist until explicit renewal.
`_review_status` owns the private legacy-quality parser and current-review join
shared with fixed-member status reads. Neither primitive ranks or changes labels.

Quality joins consume only deep reviews whose source and generation identity is
still current. A join miss preserves any legacy `quality_review_json` on the
triage row; that legacy grade can still affect existing ranking and is explicitly
unconfirmed, not relabelled current. The same join sets `review_ready` only for a
usable paper-specific digest. The server rechecks every write boundary; this flag
is advisory, not permission.

## Selection observability (not a new ranking policy)

`DailySlate.selection_policy` records the actually resolved control, quality-first
or interleave mode, including empty slates. Per-card `selection_evidence` observes
native composite presence and stored priority separately, the existing current
review join and usability result, the one cohort key, and the actual role picker's
key/quality adjustment. No extra cache reader, calibrator, model call or policy
lookup reconstructs these observations. Missing/nonfinite observations stay
unknown; operational scores retain their existing fallback and ordering semantics.
Direct DTO constructors/conversion without picker context say `not_observed`.

The card says **Relevance: moderate** at the unchanged `2.0 <= composite < 3.5`
boundaries (strong from 3.5; top pick from 4.5), separately from an AI evidence
grade. Current needs-full-text and unusable-digest states are explicit. A join
miss cannot distinguish absent, stale or failed reviews: it says unknown, not
unreviewed, neutral or poor science. Legacy row grades remain visibly unconfirmed.
One folded **Why selected** home contains role explanations, existing `why`
reasons and technical observations; it never sorts or changes labels. Surprise
and diversity are exploration, not stronger evidence endorsements.

Interleave replaces the new evidence home with exactly
`{"mode":"interleave","basis":"unavailable_blinded"}` before API projection.
The UI withholds new review/selection diagnostics when either boundary says
blinded; no arm marker is added and the existing day-level attribution log is
unchanged. This is source observability only: private real-pool diagnosis,
human usefulness/held-out ranking acceptance and issue #33 closure are unclaimed.

```
processed_feed_items ─_querying.open_ro→ rows ─drop handled ─drop trashed-GUID ─drop content dupes─┐
                                                  │ (trashed-GUID = never-show-again; content by DOI/arXiv vs decided/library)
                                       ─_candidate→ normalized candidates        │
                                                  │ (+ _relevance.build_why chips)│
                       _allocation (greedy): model picks + surprise + diversity ◀┘
                                                  ▼
                                   _dataclasses.DailySlate  ──> /api/daily
```

**Duplicate protection (slate guard).** Identity dedup (`dedup_keep_newest`, by
GUID) only catches the *same* RSS item. A paper re-arriving under a different
GUID — or one the user already trashed/added, or already in the library — would
otherwise reappear. `_fetch_primary_unhandled` (the single source consumed by
the slate, `awaiting` counter and rescoring) reads the filtered pool once per
`runtime.request_memo` scope and returns private row copies (scoring mutates rows);
the lookback window and fallback are applied per call. The pool drops, by **DOI/arXiv only**, any
awaiting card that matches a paper in a "blocking" decision
(`fetch_decided_content_keys`: selected / black_swan / user_approved /
user_rejected / dedup_library / dedup_processed, or a `materialized_zotero_key`)
and collapses same-paper awaiting copies (keep newest). DOI/arXiv-only ⇒ a card
with no identifier is never dropped (no false positives). The triage daemon does
the matching root-cause dedup at ingest (`feeds.dedup_against_processed`).

**Trash → never show again (GUID guard).** Content dedup only helps papers that
carry a DOI/arXiv, and a trashed paper re-arrives under a *fresh* `feed_item_id`
(so `_drop_handled` misses it). `drop_trashed_guids` (also used by `library/review_summary`) drops any row whose stable
GUID matches a paper the user explicitly threw away — `user_rejected` (trashed
from Today) or a `trashed`/`deleted_all` `final_outcome` (trashed inside Zotero)
— the one identifier that survives re-ingestion, so an id-less thrown-away paper
stays gone. Mirrors the daemon's trashed-GUID suppression in `feeds._tick_dedup`.

The `model` quota scales with `K` (`assemble_daily_slate`: `model = max(3, K-2)`,
surprise/diversity stay at 1), so a larger `K` actually returns more cards — the
old fixed 3/1/1 default capped every slate at 5 regardless of `K`.

**Ordering: the shared rank blend.** Candidates are ordered by `rank_score` —
the relevance × goal-text × prestige blend from `services/model/rank_blend`
(the SAME primitive the Library queue uses, so the two surfaces can't drift):
relevance = `composite_score`, goal = `goal_sim` (max cosine to the research
goals, read from `aux_context.goal_sims`; `None` folds the goal weight back
into relevance), prestige = KNOWN `citation_percentile` only (the display
ladder's composite fallback is circular and never feeds the blend). The WHOLE
deduped pool goes to the allocator — `backlog_cap` only bounds the never-empty
fallback's **cleaned unique rows**, never the picker pool (a pre-pick cap starved the
surprise/diversity roles of exactly the off-mainstream papers they exist to
find). **Deep-review QUALITY** rides on top of this: `_candidate.attach_quality_from_reviews` bridges the deep_reviews cache onto the slate by each row's `stable_feed_key` (the IN-PLACE Today review key — no Zotero write) OR `materialized_zotero_key` (post-materialize; the feed GUID can't key the library-keyed cache), and the capped `rank_blend.quality_bonus` is applied ONLY inside the FLOORED model role (`_allocation._pick_model`) — so a high-quality paper floats up only among its raw-composite category's slots in the base `rank_score` order (`rank_blend.order_within_bands`) while the un-floored surprise/diversity discovery roles stay quality-free and a below-bar paper can never be lifted in. Cards are therefore intentionally NOT in displayed-composite order.
`goal_sim` staleness: rescore-on-retrain/startup/drain plus a goals-save hook
(`services/config.update_runtime_config` → `schedule_slate_rescore_async`);
abstract-less rows are never rescored and keep `goal_sim=None` (honest absence,
ranked by composite alone). The Library lane is immune (it reads goal affinity
live at queue build).

**Window and fallback.** The shared loader removes handled/trash rows and
DOI/arXiv/GUID duplicates before testing whether the lookback window is empty.
An empty eligible window selects at most `backlog_cap` newest surviving papers;
handled rows and duplicates cannot consume its slots. A nonempty window remains
uncapped. Rescoring uses that same pool, then skips papers without abstracts.
`row_created_at` parses SQLite and ISO timestamps as UTC instants (naive SQLite
values mean UTC), including offsets and fractional seconds; corrupt eligible
timestamps raise instead of becoming an empty slate. No stored dates are changed.
The primary decision rows are read into memory; add paging only if that backlog
outgrows this local-first scan. No separate recent-row query or rescore filter.

**Relevance floor (model role only).** The `model` role and its `model_fallback`
never surface a `dont_read`-band paper (composite < `PRIORITY_COULD_READ_THRESHOLD`
= 2.0, the canonical `domain` band edge) — see `_allocation.MODEL_RELEVANCE_FLOOR`
— so a weak feed week doesn't pad Today with below-the-bar picks. `surprise` and
`diversity` are deliberately NOT floored (they exist to surface off-pattern /
off-library papers and own their predicates). `DailySlate` carries two honest
banner signals: `low_relevance_hidden` (count of dont-band candidates no role
surfaced) and `weak_slate` (no candidate reached the `should_read` band) — the
API exposes these observations for the selected cohort, not a demand to fill slots.

**Quality-first mode (`ZS_RANK_QUALITY_FIRST` / `quality_review.rank_quality_first`,
default OFF).** The user's directive — *"a high-quality paper a little bit
off-topic beats a poor-quality paper on-topic"* — as a whole-slate re-rank. When
on, `assemble_daily_slate` resolves `quality_flags.rank_quality_first_enabled()` once and
threads `quality_first=True` through `attach_rank_scores` and `allocate`:
`rank_score` becomes the quality-LED key from `services/model/rank_blend_quality`
(quality leads, topicality soft-gates) INSTEAD of the relevance×goal×prestige blend,
the additive `quality_bonus` is dropped (grade now leads the key — re-adding it would
double-count), and the model-role floor swaps from `composite ≥ 2.0` to
`relevance_score > 2` (`_allocation.QF_RELEVANCE_FLOOR`; `None` passes) — the
composite floor would hide exactly the grade-A / low-corpus-affinity papers the
directive wants surfaced (composite is ~50% the inverted 0.268 affinity axis).
`low_relevance_hidden` counts via the active floor (`_passes_model_floor`), so the
banner stays honest in both modes. Surprise/diversity are untouched (diversity sorts
by `rank_score`, so it inherits the quality-led order for free). Default OFF until
the Track-C frontier eval clears the decision rule; `rank_blend` stays the control arm.

**Interleave mode (`ZS_RANK_INTERLEAVE` / `quality_review.rank_interleave`, default
OFF; takes precedence over quality-first — it contains both arms).** The P3 online
decision instrument (ADR-A9/GAP-G11): offline eval is exhausted (A2 sits at the
oracle ceiling), so the flip is decided by the user's OWN verdicts. When on,
`assemble_daily_slate` dispatches to `_assemble_interleaved`: it builds BOTH arms'
full slates over the same pool — A0 (control, explicit `quality_first=False`) and
A2 (`quality_first=True`) — and team-draft-merges their top-K
(`services/model/team_draft`, LOCAL-date-seeded coin → deterministic within a day)
into the ONE slate the user sees. Per-item arm attribution (`a0`/`a2`/`both` + the
competitive `pair_id`) is persisted to the `interleave_log` sidecar
(`storage/interleave`, DAY-level write-once — the first slate of a day is the only
one recorded, so a later drifted-pool re-assembly can't mix two merges' pair_ids)
for the SPRT scorer `tools/eval_interleave.py`. BLIND by design: `SlatePaper`
carries no team field. Slate metadata (pool_size / hidden / weak banners) comes
from the A0 control arm. Only a legacy-policy call with `quality_first=None` interleaves; `/api/daily` now
uses the analyzed policy, so the experiment no longer collects. The daemon's
`feeds/_tick._auto_render_slate` passes an explicit `quality_first`, so a
background merge can never claim the day's log.

| file | responsibility |
|---|---|
| `__init__.py` | public surface: `assemble_daily_slate` (K-scaled model quota, blend-ordered full pool; resolves `quality_flags.rank_quality_first_enabled()` once — or takes an explicit `quality_first` arg pinning the arm — and threads it through `attach_rank_scores`/`allocate` + the `low_relevance_hidden` count; dispatches to `_assemble_interleaved` when `rank_interleave_enabled()`), `_assemble_interleaved` (P3: both arms built, team-draft-merged, attribution logged); `_drop_handled` + `_drop_content_dupes` (DOI/arXiv guard, `_BLOCKING_DECISIONS`) + `_drop_trashed_guids` (stable-GUID "never show again" guard, `_TRASH_DECISIONS`/`_TRASH_OUTCOMES`); the primary-pool decision strings (`awaiting_review`, `triaged_pending`) come from `storage.feeds_constants`, not local copies |
| `_querying.py` | read-only SQLite access (delegates to `_io.connect_sqlite_ro`); `fetch_decided_content_keys` returns normalized DOI/arXiv sets for decided / in-library papers (now also blocks on a trashing `final_outcome`, not just `decision`) (trashed GUIDs come from `storage.feeds_lookup.fetch_trashed_guids`, the single implementation shared with the daemon and review listing) |
| `_candidate.py` | raw DB row → normalized candidate dict (scores, provenance, `goal_sim` via `row_goal_sim` = max over `aux_context.goal_sims`, KNOWN `citation_percentile`, positive-only `max_author_h_index` (legacy zero→unknown), `rank_score`); also extracts the quality-first inputs from `summary` (`row_relevance_score` = LLM 1-5 `relevance_score`, `row_triage_dim` for `goal_alignment`/`methodological_rigor`/`evidence_strength` — sparse, `None` = signal absent); `attach_rank_scores(quality_first=)` adapts the cohort to `rank_blend.blend_scores` (default) OR `rank_blend_quality.quality_first_key` (quality-first); `attach_quality_from_reviews` is the bridge that joins the deep_reviews cache onto each candidate's `quality` via its `stable_feed_key` (in-place Today review) OR `materialized_zotero_key` (post-materialize) (one cache read; LOUD-warns on a 0-match join); `stable_feed_key` is surfaced on the candidate + `SlatePaper` for the in-place review trigger; `row_*` string accessors share `_row_str`/`_obj_field`; `row_prestige` (display only) prefers OpenAlex field-normalized `citation_percentile` (already [0,1]) → LLM prestige → h-index → composite |
| `_relevance.py` | heuristic, no-LLM reason chips. `attach_why` labels a whole cohort: goal chips key on the REAL `goal_sim` with pool-relative tercile bands (self-calibrating — mirrors the frontend `goalHighKeys` idiom; no absolute cosine constant). `goal_bands` requires ≥ 3 present positive goal_sims (a tercile needs 3 points) — with fewer the bands degenerate and a lone weak value (e.g. 0.2) would read "Strong goal match" right under the `weak_slate` "Light week" banner; below 3 it returns `(None, None)`, which suppresses goal chips entirely. Library chips key on `corpus_affinity` (engagement, labeled honestly: "Like papers you've saved" / "Off your usual track"); other thresholds reuse `domain`/`surprise` constants |
| `_allocation.py` | greedy role allocator (model / surprise / diversity slots); model + diversity picks order by `rank_score`; the model role + its fallback apply `MODEL_RELEVANCE_FLOOR` (no dont_read-band picks), surprise/diversity are un-floored. The capped deep-review QUALITY lift (`rank_blend.quality_bonus`) is added ONLY in the floored model role's sort key (`_pick_model`), never in the un-floored discovery roles — so quality permutes only within the raw-composite category slots of the base `rank_score` order, via `order_within_bands`; it cannot change that category sequence, win an un-floored slot or lift a below-bar paper. `quality_first=True` mode (`allocate`/`_pick_model` param): `_pick_model` uses the bare quality-led `rank_score`, without additive quality or category-slot restriction and `_passes_model_floor` swaps the composite floor for `relevance_score > QF_RELEVANCE_FLOOR` (2.0; `None` passes) |
| `_selection_evidence.py` | pure JSON-safe projections of already-observed source, review, cohort and picker operations; isolates nested evidence until final DTO projection |
| `_goal_rank.py` | Today ranker `goal_cos_v1`: `blend_scores(goal_weight=1.0)` over `goal_sim`, sets `rank_score` + `selection_evidence.rank` for the analyzed policy (`_analyzed`) |
| `_dataclasses.py` | frozen result types (`DailySlate` — incl. `low_relevance_hidden`/`weak_slate` weak-week banner signals; `SlatePaper` — includes `abstract`, `pub_year`, `goal_sim`, and `why` chips for the Today card) |
