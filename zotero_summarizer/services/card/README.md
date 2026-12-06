# `services/card/` — Today card (facts + AI)

Computes the facts the owner decides on, for ONE paper, by **reusing existing
machinery** — no new DB table, no migration. The AI card (Todo #92) adds grounded
model fields on top of those facts, gated by the existing processing-boundary
consent and served over a small API.

```
read_card(key)      -> cached AI card OR facts-only (ai_available:false + reason); never calls the model
generate_card(key)  -> facts + AI fields over the `card` stage, consent + spend-guarded, idempotent
background.start()  -> Today's top-15 + the unreviewed shelf, <=4 in flight, via the feed tick; never blocks a request
cached_preview(keys)-> shared consent/AI state + {key: cached TL;DR bullets}; no paper I/O or model calls
cached_bullets(keys) -> {key: TL;DR bullets} for fresh cached cards only
```

## AI card (card.py, _ai.py, _consent.py, _store.py, background.py)

- **Fields** (`_ai.py`, terse TL;DR #127; one grounded structured call over the `card`
  stage): the model returns `bullets` — at most 3, labelled `New` (what is actually
  new), `Take` (ONE reusable method/protocol/prompt/eval, with a verbatim evidence
  quote) and `Caveat` (overclaim / missing baseline / weak eval: a verbatim quote of
  the paper's OWN limitation, or `absence: code` when the code facts confirm it AND
  that matters for this paper) — each a telegraphic English fragment of ≤12 words,
  ≤45 words in all, dropped rather than padded. The app adds a 4th `Code` bullet from
  the facts (never from the model; nothing when no full text was read). Output is
  `ai: {bullets: [{label, text}]}` + `ai_status` per label (`ok`/`dropped`/`missing`);
  a `Take`/`Caveat` bullet that fails its grounding is dropped. Quotes use the shared
  fuzzy grounding contract; the method input is capped at 50k chars. Eval protocol =
  how THE PAPER evaluates; judge validation counts only vs humans — both from the facts.
  The facts block lists the code status plus only the text flags the collector FOUND: a regex
  that finds nothing proves nothing, so no absence of a text flag is stated to the model or
  accepted as an `absence` caveat (only `code` can be confirmed absent).
  `PROMPT_VERSION=card-ai-3` + `CARD_VERSION=card-v5-1` + the new schema change the
  cache identity, so old prose (`card-ai-1`) cards are never read as current.
- **Consent** (`_consent.py`): reuses `ResolvedStage.fingerprint()` — the same
  processing-boundary token the review stages use. `record_consent(token)` persists the
  owner's acceptance of the current `card` boundary; `has_consent()` compares against the
  LIVE boundary, so any model/option change re-gates. Without consent / AI disabled /
  offline → facts-only card with `ai_available:false` and a reason.
- **Storage + guards** (`_store.py`): one JSON per paper under `Settings.card_dir`, keyed
  by stable key + card_version + prompt hash + model (a prompt/model change misses the
  cache). Per-field status (ok/failed/missing). Spend guards: per-paper call cap
  (`ZS_CARD_CALL_CAP`), daily token ledger (`ZS_CARD_DAILY_TOKENS`), circuit breaker
  (`ZS_CARD_BREAKER_N` consecutive failures → facts-only for `ZS_CARD_BREAKER_MINUTES`).
- **Stage**: a new `card` routing stage (`ROUTABLE_STAGES`, NOT user-facing `STAGES`);
  the default hosted provider with thinking `off` in the config. Card knobs are
  operational — deliberately OUTSIDE the deep-review identity allowlist (#88).
- **API** (`api/routes/_card.py`): `GET /api/card/{key}` (cached or facts-only, never
  generates synchronously beyond facts) and `POST /api/card/{key}/generate` (single
  paper, idempotent, consent + caps). `key` is the stable/feed key.

The [local model journal](../../model_journal.md) records AI bullet
labels and whether grounding kept them, not their prose or the prompt.

## Today evidence projection (`evidence.py`)

The journal records the deterministic rule observations, including abstentions,
without persisting link destinations.

Pure projection for the bulk Today evidence pass, separate from the on-demand
facts collector. Repository URLs and registry IDs are literal observations; data
needs explicit availability and a locator, and numeric uncertainty needs an endpoint.
Each positive has a source quote and a page or section. A literal observation
(`source: rule` or `pdf_annotation`) stays literal if a model also reports it.
Only positives with locatable quotes can fill remaining Method items
(`source: jev` for confirmed Jev, `source: review` for the LLM fallback).
The quote check verifies location, not whether it answers the question.
`with_questions` adds `asked` for both model sources, including cached rows.
No `no` answers or the combined
code/data/weights criterion mark any specific fact.

The card UI joins typed records, legacy collector fields, batch facts and stored
review evidence. It keeps rule matches visible when the review marks the same
criterion `no`. The common input is `facts.slots` (or `quality.card_facts.slots`
for review facts): a list of `{slot, value, kind, source, quote, page, status}`
records, with optional `section`/`asked`. `source` is `rule | review | jev`;
wire `status` is `found | not_checked | unavailable | no_match`. A `found`
record requires a quote; `value` is display text or an HTTP(S) URL where
applicable; prompt `kind` is `example | template | released | unknown`. Slot
keys are in `cardModel.js`. An empty slot does not assert absence.

## Facts (facts.py)

Computes the facts, by **reusing existing machinery** — no new DB table, no migration,
no LLM, no UI.
The triage fallback uses `repositories.resolve_db_path()` so it honors a per-context DB override.

```
collect_facts(PaperRef)                      cache: Settings.card_facts_dir/<stable_key>.json
      │                                       (source_sha · extractor_version · per-fact fetched_at/ttl)
      ├─ _fulltext  ── library._pdf_acquire (arXiv→Unpaywall→PMC→OpenAlex→bioRxiv)
      │                 + PyMuPDF (native page text order, with PDF link annotations)
      ├─ _literal_facts ── nine quote-and-page candidates over the shared cleaned body
      ├─ _code      ── library._code_link.find_code_link (+ PDF-annotation URLs)
      │                 + third-party "released implementation" guard → own_live/promised/unclear/none
      │                 (no full text obtained → `unknown`, not a proven `none`)
      ├─ _published ── regex "what's published": prompts · eval protocol · judge-vs-human
      │                 validation WITH numbers · agent contracts · data  +  method checklist
      │                 (references removed once; publication scan keeps disclosure blocks)
      └─ _authors   ── PDF header affiliations (boilerplate stripped) + OpenAlex h-index
```

`_literal_facts.py` consumes the single cleaned review body. Repo observations use
`_code` ownership and reachability rather than a second detector. It also scans for model sizes,
prompts, variance/intervals, runs/seeds, limitations headings, participants/votes,
and platform/demo. License statements use the raw text because cleaning can
remove the notice. Native PDF page text order matches the review extractor;
only matches locatable on a page become candidates. This path does not fetch
URLs or call a model. `facts.py` maps collector statuses `not_found` → `no_match`
and `unreadable` → `unavailable` at the card boundary. Empty and operational PDFs
(or no PDF) cannot supply legacy full-text positives either. A positive means
**Found in text · check the quote**, not verification of the claim, artifact
ownership, liveness or completeness. Rules do not alter grades or Jev decisions.

## Contract

- `collect_facts(ref, *, abstract="", offline=None, force=False) -> dict` — collect
  or re-read the cached facts. Compute **on demand only** (Today top-K ≈20, paper
  open). The second call for a live paper returns from cache with **no network and
  no PDF read**.
- `resolve_ref(key, …) -> PaperRef` — build a ref, filling identity/fetch fields from
  the feed row through the existing `feed_key` alias resolver, and from a bare identity
  key (`arxiv:<id>` → arXiv abs URL, `doi:<id>` → DOI) so the acquisition chain has a
  fetchable target even with no feed row. Explicit fields win. A ref carries no
  local PDF path: full text always comes from the acquisition chain (or the abstract).
- `PaperRef.stable_key` — `arxiv:<id>` → `doi:<norm>` → `key:<key>`. Keying by
  arXiv/DOI identity is the alias handling: a feed-key and the Zotero-key for the
  same paper map to one cache entry.

## Cache & freshness

JSON per stable key under `Settings.card_facts_dir` (`data/card_facts/`, gitignored).
Each fact group carries `fetched_at` + `ttl`: **liveness 7 d** (code repo
reachability), **artifacts 30 d** (text source, published chips, checklist),
**h-index 90 d**. The cheap re-read is gated on the shortest TTL (liveness), so it
never re-fetches; `force=True` recomputes. `source_sha` is the sha256 of the
extracted text (content-change key); `extractor_version` invalidates on logic change.
`read_facts` returns legacy or expired facts immediately, including those embedded in a
cached AI card. `card-facts-4` refreshes one stale facts entry per process at a time; requests
while busy use retained facts and do not enqueue PDFs. A later read can refresh them.
A cold miss still collects on demand. Foreground collection joins an in-flight refresh
for the same key. An unavailable source never replaces retained facts on disk or in an
AI card. The refresh never regenerates cached AI prose.

## Network budget & failure

Full text and OpenAlex reuse the app's cached clients. GitHub liveness goes through
`integrations.github` (keyless HTML page, not the metered 60/h REST API) via
`_code_link`, which caps at ≤3 live probes per paper. Every step fails soft: a dead
source degrades to unavailable full-text slots, unknown code status, and
best-effort author metadata. Honour `settings.offline_requested()` (passed through to
`find_code_link`).

## Boundaries

`api → services → storage/integrations → models`. This package imports
`services.library` helpers, `integrations.github`/`openalex`, `storage.feeds_lookup`
(alias resolver) and `api.errors` only. It writes nothing to Zotero and holds no
Settings paths of its own beyond `card_facts_dir`.

## Not here

No AI calls (the AI card is a later worker, same subpackage), no new SQLite table
or migration, no HTTP route / UI. Adding tests is owner-gated.
