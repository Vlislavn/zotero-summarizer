# services/golden — labels & ground truth

Owns the training dataset and the "manual label always wins" rule. The golden
CSV is derived from your Zotero engagement (emoji tags, notes, collections);
your explicit verdicts overlay on top via hybrid ground truth. Export preserves
full source abstracts by default (the CLI's explicit `--abstract-chars` cap remains
optional). Raw markup is retained for provenance; the SPECTER2 input boundary
converts it to plain text. Export still reconciles labels, so do not invoke it as
a read-only text-repair operation.
A replayed offline verdict may repair post-commit effects only if it still
matches the latest stable/unique-legacy priority **and** rationale (not the
first alias found). An older positive UUID cannot
re-add a paper after a later rejection; the newer negative also cancels any
unmaterialized pending feed Add and clears its stale provisional outcome.
The current Zotero tag is re-mirrored on stale replays, including retractions.
Negative Today/legacy feed verdicts cancel unmaterialized approved siblings
before Apply-all, so a stale pending Add cannot later override the rejection.

Feed Review now commits training metadata with its SQLite verdict, not through
a pre-commit CSV append. Hybrid training unions these samples with CSV rows and
deduplicates stored feed aliases; existing CSV metadata wins on overlap. Labels
and their sample metadata are read in one SQL snapshot. Ordinary relabels retain
the metadata; verdict deletion removes it. Export adds DB-only samples to both
CSV and JSONL without duplicating existing rows. Existing retraction markers
still exclude historical exported verdict rows from effective training.

The app owns your explicit verdict as the current `label_verdicts` row and its
append-only trajectory in `interaction-events.jsonl`. Zotero's
`label:<priority>` tag is the portable current-label mirror: when reconciliation
detects that the Zotero value changed, it imports that value into the app's
current row and records the transition. The tag remains the **top-precedence**
signal for `goldenset._infer_label`; where no explicit label exists, derivation
behaves exactly as before. The app's current row is an operational snapshot, not
the history store.

```
Zotero engagement ─goldenset.export→ data/zotero-summarizer-golden.csv
your manual verdicts ───────────────┐
7-day materialization outcomes ─────┤   (corrects provisional "Add" labels)
                                     ▼
                          hybrid_gt.apply  (user > outcome > machine add > derived)  ──> model/ training
label_provenance: per-row "why this label?"   relabel_audit/: is labeling reliable?
label_verdicts: current snapshot + append-only user-label transition event
```

| file | responsibility |
|---|---|
| `label_verdicts.py` | the concrete current-label command seam used by deliberate writers: read prior snapshot → commit `label_verdicts` → append `label_transition` with distinct prior-user/new-user/model fields. Offline sync commits atomically in its storage transaction, then calls the same `log_committed_transition` semantic seam. Same-label user saves are transition no-ops; a machine write (`machine_add`, `auto_quality`, reconcile of a machine row) never replaces a user verdict under ANY alias of the paper (`repositories.list_label_verdict_family`); an automated row taken over by a user becomes an assignment. With `db_path` (set by `set_label_verdict`/`retract_label_verdict`) the transition's *previous* value is the latest human verdict across the paper's `feed:g:` and Zotero-key rows, so a relabel is `changed` (not `assigned`), and a change/retraction after a usable published review carries `post_read: true` (`proposal_snapshot._review_for`). The review-relabel and offline-sync callers still pass no `db_path` (exact-key previous, `post_read` false). The JSONL append is best-effort after commit (not a transactional outbox) |
| `verdict_effects.py` | post-commit effects shared by online and offline verdicts: metadata-enriched golden row, positive-feed materialization, current-state `label:*`/comment mirrors, plus the shared review-note mirror. `cancel_pending_feed_add` (negative verdict) and `release_pending_feed_add` (undone verdict: parked Add back to `triaged_pending`, still shortlistable) retire the unmaterialized siblings of a parked Add. Sync replays these on `already_applied` to repair a process crash between SQLite commit and delivery. Mirror errors propagate; metadata/materialization retain their separate enrichment result contracts |
| `goldenset.py` | export the golden CSV/JSONL from Zotero engagement signals (atomic tmp+replace so a crash can't truncate it; labels/relevance from `domain`). A `label:<priority>` tag is the top short-circuit in `_infer_label`; `label:%` is an engagement trigger so a label-only item still gets a row. On export it reconciles `label_verdicts` from those tags (`user_labels.reconcile_label_verdicts`). Preserves **all** manual verdict keys on re-export via the uncapped `repositories.list_label_verdict_keys` (a capped fetch would silently drop verdicts); strips note HTML with the canonical `services._common.html_to_text` |
| `user_labels.py` | the `label:<priority>` tag bridge: `detect_label` (read → priority, highest wins) + `reconcile_label_verdicts` → `ReconcileCounts(synced, changed, removed, differing)`: judges each `label:*` tag against the paper's WHOLE alias family. An in-app user verdict anywhere in the family (origin other than `zotero_label`) is **never changed** (the tag is usually the app's own mirror, possibly stale); a tag that differs is only reported in `differing` (`item_key, tag, user_priority, verdict_key, verdict_at`, returned as `user_labels_differing` by Refresh labels). Otherwise the tag fills the family: no verdict → one new row (origin `zotero_label`); a tag-sourced or machine-only (`auto_quality`/`machine_add`) row → updated in place (origin `zotero_label`), keeping its comment/`proposal_json`/`reasons_json`, so a label changed in Zotero reaches the app and keeps the earlier proposal snapshot. Never creates a second row for a paper; idempotent; records the assignment in the interaction log. It **retracts** a verdict whose tag was deleted only when it is **tag-sourced** (`original_derived_priority == ZOTERO_LABEL_ORIGIN`) and the item is present, live and tag-free. A first observation on a device has unknown earlier history; no old label is guessed. Verdicts typed in the Annotate UI are never auto-deleted; missing/trashed/feed/note items are skipped |
| `proposal_snapshot.py` | builds the `label_verdicts.proposal_json` snapshot (what the app proposed when the owner decided: priority, scores, projected card grade/band/freshness (never the diagnostic model self-grade), model ids, surface) for Today, paper-page/Library and review-queue verdicts; best effort, never blocks a verdict (#224). Today adds `review_ready: false` when a positive decision is saved without a review eligible for Add (Q-21) |
| `hybrid_gt.py` | the single label-merge point, precedence ladder: explicit user verdict > outcome-corrected machine add > provisional machine add > derived. An **unchecked** "Add to library" verdict (`label_verdicts.source='machine_add'`) is capped at weak `could_read` (3.0) as the effective TRAINING label — not the `should_read` (4.0) the add stamps for display intent — because the user moved it Today→library but hasn't checked the label (`_UNCHECKED_ADD_PRIORITY`). It then gets corrected by the observed 7-day materialization outcome (`processed_feed_items.final_outcome`) — **demote-only** and computed from the could_read cap, not the raw add (`outcome_correction(_UNCHECKED_ADD_PRIORITY, outcome)` → `min` of the cap and `relevance_from_signal_weight(OUTCOME_WEIGHT)`; promotions flow through the engagement export, so promoting here would double-count). `pending`/`unknown`/unmapped outcomes are not behavioural evidence → no correction. Corrected rows get an `outcome_<name>` tier segment (weight: `label_weights`); relevance values from `domain.PRIORITY_TO_RELEVANCE`. **`source='auto_quality'` verdicts (the quality gate's own `dont_read`) are skipped entirely** (`_training_label_state`; the gate would train on itself): the row keeps its derived/engagement label, a gate-only feed row is not a training/effective-label row, and `/effective-labels` + active learning drop it too. Unlike `machine_add` (a human "Add" action, hence a capped weak positive), the gate carries no human input to cap. A user relabel flips the row to `user`. **One effective value per paper**: when a paper holds user verdicts under several alias keys (`feed:g:` + Zotero key; all rows stay stored), `_one_verdict_per_paper` gives every alias key the LATEST user verdict and `_one_row_per_paper` emits one training row per such paper (the row on the winner's own key, else the first) in `apply_hybrid` and `load_hybrid_labels`; families without a user verdict are untouched. Applied by every training path — `/admin/retrain`, the daemon gate retrain, and active-learning all thread `triage_db_path` into `load_or_train` |
| `label_provenance.py` | per-row provenance via `compute_provenance` / `provenance_from_row`: which signal produced which label |
| `feedback.py` | map emoji/engagement events to training signal tiers; `_predicted_score` and `_calibration_feedback_type` are module-level helpers with named threshold constants |
| `relabel_audit/` | blind test-retest reliability study (κ, ICC, …) |

**Boundaries:** standard services rules. `emoji_signals` (shared) is the tag
taxonomy this domain builds on.

`csv_store.edit_csv` is the shared golden CSV read-modify-write boundary for
review appends, export, and ML/LLM prediction columns. A per-path SQLite lock
sidecar serializes threads and processes (10s busy timeout); the existing atomic
writer publishes one complete snapshot. No-op appends do not rewrite the file;
malformed headers/rows and failed writes raise, leaving the original intact.
The sidecar stays beside the Settings-resolved CSV; SQLite releases locks on exit.

`csv_store.read_snapshot` supplies parsed rows and the full SHA-256 of the same
read to classification, training and `csv_store.load_golden_rows` (the shared row loader). It never rereads the
file for provenance. Atomic replacement by app writers preserves a complete read
snapshot; this is not a transaction across CSV, verdict SQLite and config, nor
a lock against external in-place writers. File hashes describe bytes, not model
reuse: training owns the projection of effective fields used for its identity.

Empty exports preserve namespaced and explicit-verdict rows just like non-empty
exports; a new empty dataset has a header. Preserved samples are validated before
replacement. JSONL and reported counts use the complete merged export snapshot,
not just fresh Zotero rows. JSONL is an export snapshot, not a live mirror of later
CSV edits; the two files are individually atomic, not a cross-file transaction.

Hybrid loading honors existing `sync_changes` deletion markers for HTTP,
reconciliation and offline verdict retractions. A retracted `feed_user_label`,
`user_label` or `feed_interest` CSV snapshot (including outcome suffixes and
legacy feed aliases) is excluded from effective labels/training, not relabeled
as derived evidence. The CSV remains intact for metadata and later reassignment.
Independent engagement rows revert to their derived label; standalone imported
labels without a retraction remain valid. Older stores without sync history
retain their prior behavior; SQL errors propagate.

Online/offline deletion calls `verdict_effects.mirror_current_verdict` after the
local commit. A missing Zotero configuration leaves a durable, unacknowledged
deletion; connector/backup/write failures propagate. Repeated DELETE and applied
offline UUID replay retry it, reading current state under SQLite's writer lock
instead of replaying an obsolete value. Already-acknowledged label deletion skips
tag delivery but still checks its independently stored verdict note.
The reconciliation entry runs the numbered triage migrations, including for a
standalone CLI export that has not passed through application startup.
Reconciliation retries pending removals only through the configured reader/writer
for the same Zotero file, with Zotero closed; a read-only standalone export never
constructs a writer. It suppresses pending removals and verifies live tags before
importing a label, so a stale export is not an assignment. Observed tag absence
also acknowledges a pending retraction; later direct Zotero labels remain valid.
Feed/legacy/library aliases share the latest mirror revision. Conditional UPSERT
prevents a concurrent retraction from being overwritten after snapshot collection.
Tag-removal reconciliation also conditionally deletes its observed revision, so
a concurrent user relabel survives. Set effects share the same current-state
mirror; stale set retries cannot re-add a removed label. A newly materialized
target is revalidated even if an earlier deletion receipt already exists, since
an in-flight creation may have stamped an obsolete label. Revalidation performs
no tag write when the tag already matches. CSV enrichment retains its
separate existing post-commit behavior.

Review-note delivery takes only the database path and item key, never a submitted
body. Online save and offline set/delete/replay share `mirror_review_note`, which
reads current alias-aware note intent under SQLite's writer lock through external
delivery. A tombstone clears the app-owned note body (the marked child remains).
Connector/backup/write failures propagate, leaving the local save committed and
retryable; only unconfigured Zotero retains the optional local-first result.
The previous review-note error-as-success fallback is removed. Other verdict
enrichments retain their separately documented behavior.

Verdict label and comment delivery share the current alias-aware snapshot and
the existing system-mirror delivery owner. Closed positive-ID applying claims bind
source/revision/target and backup before native dispatch; after that commit gap the
owner reacquires the writer lock and rechecks intent, native plan and all claims.
Known native outcomes commit as history before explicit deletion ACK. Uncertain
completion blocks replay instead of fabricating success. Set, clear, delete and
old UUID replay cannot restore an older rationale. Empty/deleted comments clear an existing app-owned verdict note, but
do not create an empty child where none exists. Mirror failures propagate after
the local commit, so offline retry retains its UUID. Only unconfigured Zotero is
optional; the success response keeps its existing label/note result fields.
Reconciliation no longer acknowledges tag absence by merely leaving a label
context: the configured matching mirror must confirm both current native components.
Read-only export without that writer leaves delivery pending, not falsely complete.

When a verdict command receives no explicit original priority, it inherits only
a recognized prior reading priority, otherwise storing `unknown`. A prior
`zotero_label` origin is not inherited by a deliberate app decision, so confirming
the same category transfers ownership and advances the existing revision trigger.
Zotero reconciliation still supplies its origin explicitly and remains tag-owned.

Label provenance uses the same `detect_label` and domain relevance mapping as
export: explicit tags win before trash/veto/engagement. CSV `user_label` rows
reconstruct the tag from `gold_priority_inferred`, never the editable final value;
missing/invalid originals raise. The existing short-circuit trace exposes
`explicit_label`, so the UI explains the label instead of showing additive math.
The shared short-circuit constructor also handles trash/veto; unlabeled scoring
and final-label manual-override detection retain their existing semantics.

[Feedback analysis](feedback_analysis/README.md) owns retained input capture,
descriptive reports, the manual command and opt-in weekly scheduling/recovery.

File, JSON-write and timestamp helpers (`atomic_write`, `write_json_atomic`, `now_iso_z`, `connect_sqlite_ro`, …) come from `services/_io`, not `_common`.
