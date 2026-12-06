# services/library/review_fleet — background pre-decision of Read-next verdicts

Phase-2 fleet. It pre-decides a reading verdict for the top-N Read-next picks in the
background so the human only **Confirms** or **Overrides** — never decides from a
blank slate. The expensive judgement already happened inside `deep_review`
(read/skim/skip, the A–D grade, the abstract-vs-body overstatement check, the 3-band
quality verdict, the per-goal board), cached in `deep_reviews.json`. This fleet
**reads those cached signals** and folds them into a `ProposedVerdict`. It makes **no
LLM call** of its own.

```
reading_queue next-K undecided ─fleet (single-flight, 3 passes)─┐
   pass 1  picks w/o usable cache ─ deep_review.start(keys) ─poll─┤  ONE batched call →
   pass 2  still-needs-PDF picks  ─ _pdf_acquire (SEQUENTIAL) ────┤  deep_review fans out
           ─ deep_review.start(reacquired, pdf_overrides) ─poll───┤  PARALLEL for a remote
   pass 3  propose.propose_verdict(digest, quality, goals) ───────┤  provider (capped by its
                                                    │               max_sub_concurrency),
                                                    │               SERIAL for a local one
   verdict_store.upsert(key, ProposedVerdict) ─> data/models/proposed_verdicts.json
                                                    │
   reading_queue.build_reading_queue ─reads sidecar─┘  rec["proposed_verdict"] = …
```

| file | responsibility |
|---|---|
| `propose.py` | the **pure, deterministic, LLM-free** truth-table (uses the same assessed-item floor as review display and queue eligibility; retains raw receipt inputs): `propose_verdict(digest, quality, *, goal_summaries)` → `ProposedVerdict`. Maps read/skim/skip × grade × goal-match × quality to one priority; a high-friction or weak-evidence `read` is capped to targeted skim. **Asymmetry:** a `skip` proposes `dont_read` only on a real goal miss; match/unknown keeps `could_read`, and no digest safely degrades to could. Uncertain quality cuts confidence and flags review. Overstatements are display-only ("Possible overstatement (low reliability)"): the #189 check (132 hand-labelled claims, 4.5% definite positives) found stored flags at precision 0.03 (CI 0.01–0.17) and no better candidate, so they change no decision or confidence. Side-effect-free and unit-tested. |
| `propose.project_review(entry, *, present=True)` | display projection of a stored review: `present=True` also merges near-duplicate concerns (`library/_concern_dedupe.py`) and replaces a bot-check/paywall source with «Source text not readable» (`library/source_text.py`); `present=False` skips both so the verifier's reading-policy audit hash is unchanged by display clean-up |
| `verdict_store.py` | atomic JSON sidecar at `data/models/proposed_verdicts.json` keyed by `item_key`. `read_all()` / `upsert(key, proposal)` / `clear(key)`. Writes via the shared `_common.write_json_atomic` (tmp+replace) — same idiom as `deep_review`'s cache; path resolved via `Settings.model_dir` (never hardcoded). Each proposal row is validated against `ProposedVerdict`; invalid rows are warned and skipped while valid neighbors remain available. Invalid JSON/envelopes are uniquely quarantined beside the file with a warning and preserved bytes; proposals are regenerable suggestions, so reads resume empty instead of disabling the queue. A per-proposal version and deep-review fingerprint prevent stale suggestions from being displayed or treated as decided; reselecting them leaves human labels untouched. Holds **suggestions only** — distinct from the triage DB's `label_verdicts` (the user's confirmed labels). |
| `fleet.py` | the single-flight background job (own `FlightLatch`; its batches start `background=True`, so owner reviews outrank them) + `status()` (`{status, total, completed, proposed, no_fetchable_source, needs_library_login, browser_extra_unavailable, failed, error, started_at, progress}`). Only the current versioned review contract is usable; older cached reviews remain displayable but are recomputed before they can drive automation. `completed` counts rows **processed**; `proposed` counts verdicts **written** — so a run over PDF-less picks (`needs_pdf` / no `digest`) is `completed>0, proposed==0` and reports `status="done_empty"` (the honest "decided nothing"), never a false `ready`. The per-outcome tally names the REAL reason: `no_fetchable_source` (web article / no arXiv / no OA copy), `needs_library_login` (an attempted proxied/paywalled fetch could not use the session), or `browser_extra_unavailable` (install/setup action, never a sign-in link). `progress` carries `{index, total, deep_review}` (`index` = the batch's `completed`) so the review pass shows "paper i of n". `_select_keys` takes the next `top_k` **undecided** picks — it ranks the WHOLE library (`build_reading_queue(limit=_SELECTION_SCAN_LIMIT)`, matching the UI's QUEUE_LIMIT) then drops rows that already carry a `proposed_verdict` (the fleet's own output) or a `user_priority` (a human label), so a **re-run advances** down the queue. A fixed window was the silent-no-op bug: the queue PINS labeled papers to its top, so on a heavily-labeled library a small slice was all-decided and selected ZERO undecided picks. It runs **three passes** so the deep reviews batch into `deep_review`, which fans them out **parallel for a remote/API provider, serial for a local one** (`deep_review_fleet_concurrency` — a remote batch fans out, capped by the provider's `max_sub_concurrency` (else all N), while one on-device model is never asked to serve concurrent inference and thrash host RAM; NOT the global `TRIAGE_JOB_CONCURRENCY`, which exists to serialise LOCAL triage): **(1)** `_run_batched_review` hands every pick without a usable cached review to ONE `deep_review.start(keys)` call and **polls** until it settles; **(2)** for any pick still without full text the fleet **acquires a PDF** via `_pdf_acquire.acquire_pdf_for` (arXiv/OA headless → the university browser for Cloudflare/SSO paywalls) into a LOCAL cache — this is **SEQUENTIAL regardless of provider** (a stateful browser session) — then one batched re-review with `pdf_overrides={key: path}` (`force`: a `needs_pdf` cache is not "done" until the acquired PDF yields a digest), reviewed FROM THAT PATH without attaching the PDF to Zotero; **(3)** `propose_verdict` folds each cached digest into `verdict_store.upsert` (pure, no LLM). A cached review with no `digest` that is NOT `needs_pdf` is a **stale failure** — treated as a miss and recomputed (deep review works now). A per-item cache-read/acquire/propose failure is isolated to that key (`failed`). `_run_batched_review` reports whether `deep_review` **accepted** the single-flight slot — when a FOREIGN deep-review job (the startup prewarm, or the user's own "Run deeper review") holds it, the fleet waits for that job to drain then **re-claims** the slot for the keys it didn't finish, rather than reading the foreign job's settle as "our items failed". It gives up on a key only when ITS OWN accepted batch produced no cache entry. A per-item failure is logged and skipped; a job-level failure sets `error`. Never writes `label_verdicts`; shared deep review still writes its cache, may mirror a digest note to Zotero and rebuild an existing paper brief. |
| `prewarm.py` | The default ranked fleet selection skips keys cooling down after a matching source rejection (shared with Today and deep-review prewarm); an explicitly pinned batch is unchanged. Launch-time `schedule_on_startup(config, app_state)`, scheduled by the same `_flight.schedule_prewarm` as `deep_review_prewarm`. Spawns the fleet for the top-`quality_review.prewarm_on_startup_k` picks (env override `ZS_REVIEW_FLEET_PREWARM_K`, validated fail-loud; `0` disables). Skipped when deep review is disabled. It still schedules when `zotero_reader is None`; unavailable sources are handled by the fleet job. Daemon-thread + best-effort: a failure is logged and swallowed, never blocks boot. |
| `__init__.py` | re-exports `start`, `status`, `schedule_on_startup`. |

Acquired overrides (`AcquireResult.as_override()`) carry `{path, source, source_url}` into the durable deep-review cache, so Today materialization can reuse the validated PDF without another fetch.

The standing-goal board is a badge, never a gate: it changes no verdict, read decision
or Today eligibility (owner decision 11-08; board AUC 0.50 vs owner verdicts, see
`data/perf-20261107/speed/goal-gate.md`). A `skip` proposes `dont_read` only on an explicit
grade D, else `could_read`; the board is named in the rationale only. `goals_not_assessed` /
`active_goal_not_confirmed` are no longer emitted. Raw model actions remain provenance.
The fleet reuses the shared current-cache reader: retained-artifact/source and
policy-input bindings are checked before presentation, rather than comparing a
derived view with a raw cached-digest hash. Currentness does not authorize native
writes or authenticate scientific claims.
`project_review` is the single policy projection for cached review readers; new
reviews retain `model_digest` and fleet proposals consume that raw validated output
before applying the same cap. Full reading needs recorded full-text basis and exact
targets; unknown/missing assessments cannot manufacture a full read or a hide.
When verification withholds the writing reasons, the existing reading explanation
says so, and a cleared rating shows `writing_not_assessed` even on raw skim/skip.
A retained low rating and the warning do not change the proposed tier by themselves.
The same server grade authority projects applied `digest.grade` and proposal strength;
React and saved digest notes consume that projection. Independent grades override
raw self-grades retained at `model_digest.grade` (diagnostic only), including explicit
ungraded non-paper, insufficient coverage, unknown and evaluator-failure states. Only real legacy absence permits a self-grade
fallback. A retained new-model snapshot with partial quality stays ungraded; it
cannot borrow the raw self-grade. Material flags and missing critical
support keep a concept-only warning for read, skim and skip alike. The policy never
promotes a skip merely to display that caveat. Search's new targeted API briefs
reuse this projection, retaining raw model output separately.
Calibration also validates injected proposals against `ProposedVerdict` and
human labels against the supported priority set. Its agreement denominator uses
only valid human/proposal pairs; malformed rows do not discard healthy neighbors.

**Surfaces:** `reading_queue.build_reading_queue` reads `verdict_store.read_all()` once and
attaches `rec["proposed_verdict"] = proposals.get(item_key)` to each row — **but never
routes the proposal through `_verdict_priorities`**, so a `dont_read` *suggestion* can't
auto-hide a paper (only the user's confirmed `dont_read` label does). Routes:
`POST /api/library/review-fleet/run {top_k | item_keys}` → `fleet.start`; `GET
/api/library/review-fleet/status` → `fleet.status`. Wired into `lifecycle.startup`
next to the deep-review prewarm.

**Pinned vs. self-selected picks.** `fleet.start(item_keys=…)` reviews EXACTLY the
given picks; this is how the client's **"Review cool papers"** loop targets its cool
(must/should-read) set. Without `item_keys` the fleet falls back to `_select_keys` (the
next `top_k` undecided rows in queue order — the startup-prewarm path). The two axes
differ: the queue ranks by the relevance×goal×prestige **blend**, so a cool-by-band
paper can sit deep in the queue while a higher-blended `could_read` row is near the top;
`_select_keys` is band-agnostic and would review the could rows first, so the client
pins its cool keys to keep the fleet and the UI's "cool" count on the SAME rows.
An explicit empty list is a no-op (`accepted=False`), preserving job status even
while another run is active. Only omitted/null keys select the queue automatically.
Explicit keys are snapshotted and deduplicated in first-seen order before scheduling;
`top_k` does not truncate them. The shared entry point checks state-path components,
symlinks and the library namespace (rejecting feed/note keys) before claiming a slot.
Invalid input yields 422 without work or status changes. This is not an existence
check or an eight-character Zotero-key grammar; the reader resolves actual records.

**Boundaries:** imports `deep_review`/`reading_queue` (sibling library modules),
`_flight` (shared single-flight latch), `models.triage` (`ProposedVerdict`), and
`settings` (the project-local model-dir path) — standard `services/` rules.

File, JSON-write and timestamp helpers (`atomic_write`, `write_json_atomic`, `now_iso_z`, `connect_sqlite_ro`, …) come from `services/_io`, not `_common`.
