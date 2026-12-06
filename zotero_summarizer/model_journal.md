# Local model journal

The model journal is for comparing model and rule decisions with the owner's
labels. It is not a review cache, a billing ledger, or a feedback log. It is
never read by ranking or review. No new requests are sent to any provider.

## Location and controls

`Settings.model_journal_dir` is `data/model_journal/` under the selected project.
The process appends one JSON object per line to `YYYY-MM-DD.jsonl` (UTC date).
New directories and files are owner-only (`0700` and `0600`). Set
`ZS_MODEL_JOURNAL_ENABLED=0` to stop collecting; this does not remove existing
files. `ZS_MODEL_JOURNAL_RETENTION_DAYS` defaults to 400 (valid range 1–36600).
The first successful append per UTC day per process prunes older daily files.
An idle or disabled process does not prune. Delete old exports separately.

The producer never waits for filesystem I/O. The writer has a 256-entry queue
and a 64 KiB row limit; an oversized decision becomes an abstention marker.
Full queues and write failures can drop events and produce at most one warning
per process. Clean exit allows up to 250 ms to drain; hard termination can lose
pending rows. The journal does not retry or affect model calls or verdicts.

## JSONL v1

| Field | Meaning |
| --- | --- |
| `schema_version`, `ts`, `stage`, `kind` | `1`, UTC ISO 8601, decision stage, `model` or `rule` |
| `paper_key` | `stable_feed_key` for Today/feed papers; native Zotero key for native-only callers |
| `content_sha256`, `text_length` | SHA-256 of UTF-8 extracted text and character count, before per-stage prompt selection; extractors can yield different hashes for the same PDF |
| `provider`, `model`, `model_version` | Configured route, requested model, provider-reported model revision when observed (pinned revision for Jev) |
| `prompt_schema_hash` | SHA-256 of stage template/contract and response schema; excludes interpolated prompts and user/paper content |
| `tokens_in`, `tokens_out`, `tokens_cached`, `seconds` | Provider-reported counts and call wall time; cached tokens are a subset of input where reported |
| `usd_estimate`, `finish_reason` | Jev Today budget estimate (not a bill), zero for known local calls/rules, otherwise `null`; allowlisted terminal reason when observed |
| `phase`, `attempt_id` | Optional original review call label (e.g. `generator_parse_retry`) and per-review correlation ID |
| `decision` | Stage-specific allowlisted features and status; failures use controlled reasons or exception class, not messages |
| `output_anomaly` | Review calls above the invoked client's configured output budget or at least 7× the stage median: trigger flags, budget, median, reported reasoning tokens, visible reply character/newline counts and a Unicode general-category histogram (letter, number, punctuation, etc.). No reply text is retained. The median uses the previous 5–50 token-reporting calls in the process for that stage; reply statistics are null when not exposed by the completion hook. |

Unknown or inapplicable telemetry is `null`, not zero. Each observed review
invocation gets its own model row, while an additional rule row may describe
validation, a fallback, or a retained result. Jev groups initial questions and
segment confirmation into one checklist decision; it does not report tokens or
finish reasons. Today uses the published reserve estimate, not actual charges.

| Stage | Decision features |
| --- | --- |
| `jev_checklist` | Every checklist key: `yes`, `no`, `abstain` or `not_applicable`, grounded selected quote if available, `confirmed`, and reasons; rounded probability, threshold band, choice index and confirmation probability when available |
| `evidence_rules` | Registry/link/data/uncertainty detections, source/page, quote if retained, code state; no match is abstention, not negative evidence |
| `digest`, `correction` | Reading decision, basis and structured technical parameters when available; correction also lists returned field names; digest rule row captures the retained policy projection |
| `verifier` | Per-claim support and passage indices; accepted/grounding-checked rule rows also carry claim hashes and field names, without claim text |
| `quality_rubric`, `quality_verify` | Per-item `yes`/`no`/`na` or `confirm`/`reject` in returned samples; retained rubric and derived grade/band in the rule row |
| `paper_type`, `overstatement` | Type/secondary/confidence and retained fallback; count of flagged overstatements |
| `goals`, `card_tldr` | Goal relevance and retrieval/abstention features, or per-bullet labels and retention status; no goal text, summaries, or bullet prose |

Paper bodies, rendered prompts, raw model payloads, endpoints, credentials,
cookies and provider error bodies are not journal inputs. Grounded evidence
quotes are short (480 characters); parameter strings are limited to 120
characters per field or entry. URL- and credential-like spans in those fields
are omitted, so a recorded `yes` can have a redacted quote. Treat the journal
and exports as private: short literal excerpts may still be sensitive.

Gate scoring, model-call internals hidden by SDKs, map/section/method-card
prose, cache hits, and unrelated model workflows are not covered. The new
journal does not change PDF acquisition or cache policy.

## Export with owner labels

From the repository with its environment active:

```sh
python tools/export_model_journal.py --project-root /path/to/project --output /private/new-training.csv
```

The reader opens the project's `label_verdicts` database read-only, uses the
existing feed/library alias resolver when present, and joins each decision to
the newest `source='user'` verdict by date then row ID. It creates a private
CSV at a **new** path, outside the journal. `stage_features` is JSON for the
stage's `decision`, and `owner_label`/`owner_label_ts` hold the current human
label and its timestamp. Unlabelled decisions and machine-only labels are
excluded. Incomplete/malformed/unsupported rows are counted and skipped.

This is a current-label snapshot, not an as-of reconstruction or a causal
training split. Use timestamps if training should exclude decisions made after
the owner labelled the paper; group all rows for the same paper in the same
split. Alias resolution for the join does not rewrite the recorded key.
