# Features

Find what you want to do below: each paragraph says what you do, what you get and the
limit to know, then links to the code and tests. AI output is never scientific validation.
Configuration defaults live in the generated [override reference](overrides.md).

## Get started

### Setup and configuration

Run Setup (it opens on first launch; `zotero-summarizer setup` works in a terminal) to
choose research goals, Zotero paths and AI or ML-only mode (ML-only uses the local
relevance model without an LLM). Missing `goals.yaml` and `.env` are created, existing
configuration is never overwritten, and app state lives in the gitignored `data/` folder;
keep `.env`, account sessions, library exports and model files out of Git. Zotero desktop
is optional for RSS triage but required for library and PDF work, and the app never
installs Ollama for you. Saving settings is not verification: **Ops → System → Check
readiness** (or `zotero-summarizer doctor`) tests the setup, and local mode passes only
after both a working model answer and a dry run that writes nothing. Local-model checks
report **unknown** instead of guessing when memory or runtime safety evidence is missing;
free RAM or a model list is not a safety certificate. [Code](../zotero_summarizer/services/setup/) · [Tests](../tests/test_setup_doctor_runtime_identity.py) · [Browser reflow](../tests/test_setup_surface_browser.py).

### Task settings

Settings shows a saved summary and opens one task at a time: AI mode and connection,
Zotero paths, library access or language; **Today** owns **Article selection** and **RSS
sources**, **Weekly** owns **Telegram sources**, and **Ops → System** owns readiness and
calibration. Each task saves only its own fields (there is no Save-all), and leaving with
unsaved or pending changes asks first; leaving never cancels or rolls back work already
sent. An uncertain save reply leads to a reread, never an automatic retry, and saved Zotero
paths apply only after you restart the app. **Calibrate reviews** measures how much input
your model handles; it does not certify output length or provider availability, and an
unfinished or unknown run blocks another start. Article goals and the terminal-managed
Telegram interests are separate and not synchronized. [UI](../frontend/src/pages/Settings.jsx) · [Navigation controls](../frontend/src/pages/Settings.navigation.test.jsx).

### Model routing

Use **Settings → AI connection** to choose the default model and any per-task
model (feed triage, backlog, deep review), or save a **Fallback for deep review** for manual switching only. Pick a saved connection or **Add
server**; **Connect** explicitly approves that exact address and authorization and fetches
its model list, then you choose a model (or type its ID), select tasks, review the
before/after impact and **Use** it, leaving other tasks and Telegram untouched. Keys come
from a named environment variable or the OS keyring and are never shown; servers without
authentication need none, a saved custom server needs current approval before metadata or
tests, and invalid existing configuration is never overwritten. **Test saved model** and
**Test selected tasks** send one tiny prompt to the default or each selected task route and
show the reply or a specific failure (HTTP status, timeout, empty answer, or **unknown**
when local runtime safety evidence is missing) without provider error text; they do not
prove structured output or real-paper processing and never retry, reroute or download a
model. An uncertain save reply
leads to a reread, never a replay, and **Cancel** does not undo already-saved connections
or keys. [Code](../zotero_summarizer/services/llm/) · [Tests](../tests/test_provider_routing.py).

### Review depth

**Settings → Review depth** picks **Thorough** (default: the model reasons before writing, quality checks run 3 times) or **Fast** (no reasoning, one quality check). On 4 test papers Fast cut the writing step by 50–75% and quality calls by half, but wording changed on 3, one failed verification and one grade changed. It applies to the next review; reviews made under the other depth show as outdated. [UI](../frontend/src/components/settings/ReviewDepthChoice.jsx).

### Offline models

Run `prefetch-models` while online to download the configured ML models once;
`prefetch-models --check` lists what is cached without downloading. Strict offline mode
refuses anything not cached. Local-first does not mean offline: hosted
models and public-source lookups send their inputs over the network and stay unavailable
offline. [Code](../zotero_summarizer/cli/_app.py) · [Tests](../tests/test_offline.py).

## Find papers

### RSS subscriptions

Open **Today → RSS sources** to add feeds or import your Zotero feed subscriptions; Today
needs at least one enabled source. Saving a source, refreshing its entries and triaging
papers are separate actions, and results tell "nothing new", "skipped while offline" and
"source failed" apart. A feed with only undeclared XML namespace prefixes still loads with a
visible warning; other malformed feeds are rejected. Practitioner sources work through the same
path: HackerNoon tag feeds (e.g. `https://hackernoon.com/tagged/ai-agents/feed`,
`https://hackernoon.com/tagged/agentic-ai/feed`) get a practitioner triage prompt by host.
[Code](../zotero_summarizer/services/triage/feeds/) · [Tests](../tests/test_rss_api_routes.py).

### Search

Search by topic and confirmed constraints to get deduplicated candidates and selected
reviews. Result links are real web or identifier addresses, never guessed from titles.
Adding a result to Zotero is always your explicit action; after an uncertain Add, recovery
reuses the same planned item instead of creating a duplicate. Every Add (Search, Today, Feed review) first checks the library — same DOI, same arXiv id, or same title and year (±1) — and links the paper you already have instead of creating a copy; the existing item is not changed. After an Add (also Today's and Feed review's Apply approved) an open-access PDF is attached to the new item when one exists; if none is found or the network is off, the Add still succeeds without a PDF. When a Checklist engine is on (Settings → Checklist engine, local or cloud), a new Add is also filed into up to three topic folders it picks from your topic tree (`data/topics/tree.json`; Search Add shows them as `filed`); when the engine is off, unsure or unreachable, the paper lands in Inbox only and the Add is never blocked. Provider diagnostics tell an
empty result apart from a failure but say nothing about relevance or complete coverage. [Code](../zotero_summarizer/services/search/) · [Tests](../tests/test_search_materialize_recovery.py).

### Related saved papers

Open **Find similar papers** on a paper's review page and choose **Show related saved papers** to find similar saved papers, including
ones you have read. Versions sharing an identifier count as one result (titles alone never
merge papers), and versions of the seed and papers you rejected are excluded. Optional
note assessment sends the full seed and candidate context, including your notes, to the
displayed review model, possibly hosted, only with explicit consent, and editing those
notes makes an earlier assessment stale; without consent, results are metadata-only. Citations show which
comments the model used, not proof that they support its claims, and ordinary Search views
never show this private context. [Code](../zotero_summarizer/services/library/) · [Tests](../tests/test_related_client_consent.py), [session privacy](../tests/test_related_session_projection.py).

### Saved-paper discovery

Open **Find similar papers** on a paper's review page (saved or feed-only) and use **Find new relevant** to get public OpenAlex candidates that are not
already in your library. Search providers receive only public metadata; sending your
private seed comments to the named model needs separate consent. Stale results are
rechecked, and discovery never adds a paper: Add stays your explicit action. [Code](../zotero_summarizer/services/search/) · [Tests](../tests/test_discovery_server.py).

### Conferences

List the conferences you follow in `data/conferences/config.yaml`, open **Conferences** and press **Update**: the page shows
«≈N requests» first, and only that press reads the free Crossref list (ASCO, AACR, ESMO, ESMO AI). You get **Late-breaking**
(abstract number starting `LBA` or `LB`), then **All abstracts** by page with title search; all other levels are shown as unknown, with the rule
that decided each. Abstract text is collapsed, stored only under `data/conferences/` and never enters Today, Search or the
paper pool. A failed download keeps the previous list. ESMO lists are titles only; **Import abstracts…** merges your own CSV/XLSX
into any list, offline. No scoring, topics or model. [Code](../zotero_summarizer/services/conferences/) · [Test](../tests/test_conferences_leak.py) · [Import test](../tests/test_conferences_import.py).

## Choose and read

### Daily triage

**Today** ranks RSS papers against your research goals and lets you **Add** or mark **Not interested**
them; **More → Triage backlog** shows the current step, papers scored (out of the unread total
when known), and elapsed time. **Ops** monitors or cancels review jobs started from Library.
Today decisions save with or without a review. Must / should / could on a paper with a usable full-text review also adds it to your Zotero Inbox (if Zotero is open, the Add waits — the banner and toast say to close Zotero and apply it in Ops › Feed review). Without a usable review the decision saves and no Add is queued. Bulk Add still needs a review; Not interested adds nothing. Undo takes back the decision, never an item already in Zotero. Deciding a card (must / should / could / Not interested, or the bulk Add / Not interested) removes it from the list at once and shows one toast for 8 s: Undo restores the card undecided in place, and optional reason chips (positive set for must/should/could, negative set for Not interested) are offered in the toast. Decided papers are kept in the retained visit, so they are not re-shortlisted and do not come back on reload; a card that needs attention (failed action, read-marking or note error) stays. Adds that wait for Zotero show only in the banner “N papers wait for Zotero” with a link to Ops › Feed review. When every paper is decided Today says “All caught up”. The optional
background daemon runs the same pipeline but never adds a paper to Zotero. Abstract-only
triage never recommends a full read; that decision comes from the full-text review.
Today warns when preparation could not analyze papers or the review model could not be reached;
while analysis is running, Today shows the current paper, time spent and the average once available; if **New Shortlist** adds no papers because analyses failed, its result says why. The same banner lets you switch to a saved fallback or switch back (earlier reviews then show as outdated), and **Retry now** only retries failed papers.
Today also records, locally only (`data/today-exposure/<day>.jsonl`; `ZS_TODAY_EXPOSURE_LOG=0`
turns it off), which papers it showed, how long each stayed on screen and which links
you opened. The quality gate defaults to marking grade D and flagged grade C with a
**Quality flag** chip, not hiding them. `ZS_QUALITY_GATE_MODE=hide` enables exclusion
for those grades, not for flagged grades A or B. In hide mode, up to two clearly
labeled **Random check** papers per day can appear outside the regular ranking
(`ZS_TODAY_EXPLORATION_SLOTS`). Switching modes does not undo earlier auto-hides.
When Zotero has not yet uploaded papers in your library to its cloud (they are missing on the iPad until it does), a line under the Today title says «N papers waiting for Zotero sync»; it is hidden at 0 and when Zotero cannot be read, and the app only reads Zotero's database to count them. A review that is outdated but still of the same PDF stays on Today with an *Outdated review · Regenerate* line (a different or unresolved PDF is left out). The same list shows pending cards after reviewed papers, with relevance, the opening two sentences from the abstract, and the known review state instead of an empty TL;DR button. Queue position and time appear only when known. Unchecked facts are marked unknown and Add still needs a review. **Show more** reveals the rest without changing the order, and older papers can be browsed separately. Expand the header counts to see what the feed filter and quality check left out. Open a pending paper to run its review; finishing it does not move the card. **New shortlist** picks up the finished review and its tier if eligible. [Code](../zotero_summarizer/services/triage/) · [Tests](../tests/test_review_eligibility.py) · [Source-mode boundary](../tests/test_abstract_reading_boundary.py).

### Today cards
Today's optional evidence pass checks papers in the current browse order, including those waiting for review. Green icons mark literal matches in the paper, not proof that a repository belongs to the authors or that its code works. Amber `AI` icons mark possible matches: about half of 86 sampled quotes supported the claimed fact when judged on the quote alone. Open the icon to read the question and quote side by side. Unchecked or unsupported facts stay unknown. The pass never changes tier, grade, order or ability to Add. Triage backlog, the feed tick or `POST /api/daily/evidence/run` can start it. Reading Today and polling cached results do not start it. Set `ZS_EVIDENCE_PASS_ENABLED=1` in the server configuration to run local PDF rules. Enable `ZS_EVIDENCE_PASS_ALLOW_CLOUD=1` separately to send the paper title and extracted text from freshly fetched public PDFs to hosted Jev; browser-session and shared-cache PDFs stay local. Both flags default off. Maxima default to 60 attempts per run, 300 per local day, and $1.00 per local day in estimated Jev reservations (not an invoice cap). [Settings](overrides.md) · [Code](../zotero_summarizer/services/triage/today_evidence.py). Each Today paper has a **decision card**: the deterministic facts (full text, own code + liveness, what's published, who's behind it) plus, with your consent, grounded AI fields — an English TL;DR of at most four terse bullets — `New` (what is actually new), `Take` (a method, protocol or prompt you could reuse), `Caveat` (overclaim / missing baseline / weak eval) and `Code` (own repo or not); quotes are checked against the paper and a bullet is dropped rather than padded. Without consent (or with AI off / offline) the card is facts-only and says why. Cards use a separate `card` model (operational, never affecting a review) and are generated ahead of time for Today's top papers, so opening one is instant; generation respects a per-paper call cap, a daily token cap and a circuit breaker. [Code](../zotero_summarizer/services/card/).

### Library list
**Library → Read next** shows one status row under the title, with the Library jobs control at its right edge (offline, load error, scoring, or `Scores updated … · N not scored · N Zotero changes to apply ›`) and one message per empty list, never stacked banners. **Filter** opens a sheet: searchable Collection and Tag that apply at once, Rigor, Goals, Code and Model guess chips with counts (Rigor and Code have a `Not reviewed` bucket), Journal, Prestige and **Show read papers**; applied filters show as chips with one **Clear all**, and the search text, filters and Show read are in the address. The closed **Library jobs** panel holds Rescore, **Send to Zotero…**, **Fetch missing PDFs…** and the top-pick reviews; a job's result appears in the status line. Send to Zotero and Fetch missing PDFs always ask first in a sheet (paper count, one backup line); the Send receipt shows the backup path and the failed and skipped counts. [Code](../frontend/src/components/library/LibraryStatusLine.jsx) · [Tests](../frontend/src/components/library/libraryStatus.test.js), [filters](../frontend/src/components/library/LibraryFilterSheet.test.jsx), [jobs](../frontend/src/components/library/LibraryJobsPanel.test.jsx).

### Library detail and verdicts
Tap a Read next row to open the paper in a full-screen sheet (phone) or a split view (wide screen); the address carries `?open=`, ‹ › walk the undecided papers, and closing returns to the row. Choose a verdict in the bar: it saves at once, the row updates in place, the next undecided paper opens, and an 8 s **Undo** is offered (the ❌ tag request is sent after that window and cancelled by Undo; a batch of verdicts has one Undo). Opening a paper builds nothing and writes nothing. Keys: `j`/`k` move, `1`–`4` verdict, `z` undo, `Enter` open, `Esc` close, `/` search; they are silent while you type. [Code](../frontend/src/components/library/LibraryDetail.jsx) · [Tests](../frontend/src/components/library/LibraryDetail.test.jsx).

### Read next order
Library → Read next has ONE **Order** list: Balanced (the server order), Relevance, My goals, Rigor first and Custom (four sliders), then Zotero's own fields (title, date added, …) with a direction arrow. A preset re-sorts the list at once on this device, remembered per device; your own Must read stay first, nothing is hidden, a line under the toolbar shows the shares and how many papers each signal is known for, and **Why it's here** in the opened paper shows its group, each signal's weight × value and the key. A Zotero field replaces the ranked order. While a search runs, offline, or when the model is not ready, the presets are disabled with the reason shown. Order changes only this list: Zotero rank numbers, «Review top N» and Today keep their own order. On a phone the shares line waits behind ⓘ. [Code](../frontend/src/utils/readNextOrder.js) · [Tests](../frontend/src/utils/readNextOrder.test.js).

### Reading reviews
Open a paper in **Library** to get a digest, a reading plan beside the action, and figures; when the app downgrades **Read** to **Skim**, it shows why. Claims are checked against the original source, not the generated summary, which is still not scientific validation. Review text drops identified reference lists, acknowledgements, funding/licence boilerplate and running headers while keeping appendices. Whole-body mode is the default for non-lean remote routes; `deep_review_context_window_tokens` enables it on any non-lean provider, including a loopback OpenAI-compatible shim. The cleaned body fits up to the effective window; above it the digest reads in parts and records a "Long paper" note, claims use the full cleaned body, and the rubric selects a window. Lean routes and local routes without an explicit window use configured caps and show a "Partial read" note when the body exceeds the cap. A changed prompt or route can make a saved review outdated. Valid outdated reviews stay visible with a reason and can be regenerated; incomplete reviews remain withheld. A failed new attempt keeps the last valid review, and stale or unverified figures are marked until rebuilt; saved data is never silently rewritten. If a job's status is unknown, use the read-only retry; it never starts a duplicate review. Web articles are reviewed from extracted text, not a visual copy of the page. [Code](../zotero_summarizer/services/library/) · [Tests](../tests/test_review_source_boundary.py).

### Method card
On a paper's review page, **How it works** (above Findings, one fold: the card, then the digest's Methods and Limitations) explains the method: core idea, what it was compared against, what the authors claim is new, and up to three steps to repeat it. **Build card** reads the whole paper once with the review model; a row appears only if its quote is found in the paper, and each row's § opens that quote. It starts collapsed to a short paragraph (**Expand** shows all four blocks); a card that could not be tied to the paper shows only «Step-by-step view unavailable for this paper.»; a failed build can be retried after 5 minutes, and a card never changes the review. "Novelty N/5" is no longer shown. Closest-prior-work checking is not built yet. [Code](../zotero_summarizer/services/library/method_card/README.md) · [Tests](../tests/test_method_card.py) · [UI](../frontend/src/components/paper/review/MethodCard.jsx).

### Paper questions and notes
Ask a question about a paper, even before it has a PDF or review, to get an answer quoted from its source, or an abstention when the source does not support one; answer modes that read the raw PDF need the PDF. Questions and manual notes are saved separately from answering, and a failed save keeps your draft with a **Retry** button instead of resending automatically. Leaving a paper with an unsaved note asks first: cancelling keeps the draft, and leaving never saves it silently. A note saved in the app is not yet confirmed in Zotero. [Code](../zotero_summarizer/services/library/review_questions.py) · [Tests](../tests/test_review_questions.py) · [UI](../frontend/src/pages/PaperReviewPage.jsx) · [Navigation tests](../frontend/src/pages/PaperReviewPage.test.jsx).

### Review feedback
On a paper page, **Give feedback** outlines each part of the review (verdict, top sentence, rigor, red flags, metrics, strength/weakness, reading plan, findings, assessment, relevance, methods, code link; **Whole review** in the bar). Tap a part, pick any of eight reasons (such as "unsupported fact", "too long", "good as is") and/or write a note up to 1000 characters, then **Save**; Esc or **Done** leaves the mode. Feedback is stored per part, paper and review version, so a regenerated review starts clean; **Your feedback on this review** lists it with Edit and Withdraw. Each save writes an evidence package under `data/review_feedback/` (your words, the text each part showed, the review as stored, the paper text re-extracted from its PDF and a PDF copy up to 25 MB, with hash checks against what the review read). `zotero-summarizer review-feedback list|check` shows the packages and searches the part text in the paper; a recorded verdict appears as «Checked: …». All feedback downloads as one JSON file. No tokens or network are used. [Code](../zotero_summarizer/services/library/review_feedback.py) · [Tests](../tests/test_review_feedback_parts.py).

### Saved papers from the command line
`zotero-summarizer similar "<query>" [--limit 10] [--json]` runs the same «Meaning» search as the Library page without the server (one line per paper with a `zotero://` link; also works while Zotero holds its database locked: the last copy is used and marked stale). [Code](../zotero_summarizer/cli/_similar.py) · [Tests](../tests/test_cli_similar.py). `zotero-summarizer candidates <note.md> [--limit 10]` picks up to 10 saved papers for one Obsidian note: a local model (the Feed stage model; nothing leaves the machine) turns the note into an English query, the «Meaning» search returns 15 papers, and papers the note already links or was offered, papers whose deep review graded them D and papers the local model calls not useful are dropped. It prints JSON and never writes the note; the vault's «Кандидаты из Zotero» button adds the lines. [Code](../zotero_summarizer/cli/_candidates.py).

## Save results

### Zotero changes

Every write to Zotero (an explicit **Add**, a metadata edit, an approved **Pending**
change, or a verdict and rationale mirrored as a note) backs up the Zotero database first.
Pending changes wait for your **Apply** or **Reject**, and a stale selection is refused as
a whole; mirrored verdicts never count as approving Pending changes. A generated review
note enters Pending only after its review is published, and staging it is not "saved to
Zotero". When a write's outcome is uncertain, the app shows it as unconfirmed and never
replays it automatically; because the app and Zotero keep separate databases, a partial
write may need repair in Zotero. [Code](../zotero_summarizer/services/zotero/) · [Tests](../tests/test_pending_confirmation.py), [rejection](../tests/test_pending_rejection_atomic.py).

### Keeping the library clean

Add papers from the app when you can: every app Add checks for an existing copy (DOI, arXiv id,
title and year) and attaches an open-access PDF when one exists. Adding with
the Zotero connector also works, but it bypasses those checks, so duplicates, missing PDFs and
unfiled papers can appear. Topic collections hold topics only; reading status stays in `label:*`
tags. A paper may sit in several topic collections.

### RSS read-state backups

Marking feed items read in Zotero backs up the Zotero database first and prunes old
backups (keeping five) only after a successful write. When the backup limit blocks a
sync, stop automatic syncs, export and inspect the snapshots, then make room before
retrying. A cleanup failure after the write does not undo it. [Code](../zotero_summarizer/integrations/) · [Tests](../tests/test_raw_feed_backup.py).

## Learn from decisions

### Labels and learning

Assign, change or retract reading verdicts to supply labels; the app keeps their history.
Retraining turns the labels into the relevance gate, the model that filters feed papers.
Label refresh and retraining are blocked while the classifier configuration is unknown or
failed, rather than guessing a model. Feedback describes the papers you reviewed, not
unbiased classifier recall. [Code](../zotero_summarizer/services/golden/) · [Tests](../tests/test_verdict_training.py).

### Model history and restore

Use `goldenset model-history` to list model snapshots and `goldenset restore-model` to
restore one; the current model is kept. Restart the daemon to load the restored model;
restoring does not show that predictions improve. [Code](../zotero_summarizer/services/model/classifier_backup.py) · [Tests](../tests/test_model_backup_rollback.py).

## Get digests

### Weekly digests

Open **Weekly** to browse and download saved research-feed reports, with
project-oriented engineering cards, as JSON or Markdown exactly as saved. Browsing never
generates anything; generating a report (`research-feed run`) and queueing optional Zotero
changes are separate explicit actions. Reviews still awaiting qualification stay visible
with their reasons and links that do not start a review, and only an observed download
failure lists a paper for manual full text. Matches to your project goals appear as
unverified notes, not confirmed uses or new ideas. Exports include source hashes but not
your private file paths or focus text, and malformed saved data is refused or shown as
unavailable, never repaired or regenerated. [Code](../zotero_summarizer/services/research_feed/) · [Tests](../tests/test_research_feed_web.py) · [History admission](../tests/test_research_feed_ranking.py).

### Telegram news

In **Weekly → Telegram sources**, choose public channels, groups or forum topics, a local
model and work limits and allow reading them once (a remembered, revocable checkbox). **Weekly** (linked from Today) shows
**Channels** with the digest age and one **Check channels** button: it runs in the background with staged progress and English errors, and new posts appear when it finishes. **Trends** come first: the top 5 of up to 15 topics (**Show all N trends**) the channels discuss now, each with a short label, a one-line gist, a new/growing/hot marker against the previous week and — always visible — where it comes from («12 posts in 6 channels this week (11 the week before) · @a, @b and 3 more»). Opening a trend shows its notable ideas/tools and the posts behind it: those with a discussion card link to the card on the same page (a card marked Done opens under «n read»), the rest open in Telegram, and it says plainly when none has comments yet («2 of 4 posts have a discussion card»; comments are collected only for the most discussed posts of each check). **Load discussions** in an opened trend reads, after a confirmation on every press, the comments of up to 12 of its posts that had replies — through your Telegram session, read-only, no model — and shows them in a collapsed **Discussions** block with a «Telegram ↗» link per comment; during a Telegram rate limit it says «Telegram asked to wait until HH:MM» and sends no request. Below, compact **Discussions** cards: channel, age, an **Open in Telegram** link to the original post (the stored permalink; none shown when a digest has none), headline, a few discussion lines (one per picked comment, plus a «Disagreement» line when two picked comments clash) where each line expands to the exact comment(s) it cites, each with a «Telegram ↗» link to the original comment when its discussion group is public (none for private groups or comments stored before permalinks); lines are checked by a local NLI model (`data/models/nli-mdeberta`), **Highlights (n)**, **All comments (n)**, **Details**, a «Continues …» line for series posts and «Also in: topic». Authorize
your Telegram account once in a terminal with `zotero-summarizer research-feed telegram-auth` (shown as one
copyable command on the page; optional `telegram` extra); the app never joins
chats, sends messages or reads your personal inbox, and saving or viewing never collects or
generates. Each run reads a bounded newest window, so reviews are concise syntheses, not
complete histories; coverage, truncation and errors are saved with the report, and earlier
threads are kept when a later post fails. One pipeline now fetches incremental posts, drops
forward and near-duplicate reposts, keeps the posts closest to your goals (top per channel
above a threshold, always a minimum), and fetches comments only for those kept posts that
have replies; a Telegram rate-limit keeps the posts without comments and never drops the
channel. The kept posts get a 2–3 line discussion summary that cites comment ids, or the top
comments when no model is selected. Processing uses only the selected local model,
never a cloud fallback or silent clipping, but a model name does not prove the server's
limits or your hardware are safe, and linked papers are cited, not verified. Collection runs
only from the UI; the one-time `telegram-auth` command is the sole terminal step. Up to ~30
channels are allowed. Every run is also saved: **Past digests** lists them by date (with a lead topic, discussions · unread) and opens one with the same cards; unread come first, **Done** collapses a discussion to one line behind «n read» (**Mark all read** per digest, with Undo), and under **Details** one **Your feedback** group (Useful / New to me / Want to try / Good discussion, Not a fit, a note) is stored and downloadable via **Export feedback**. The digest is persisted under `data/research_feed/telegram/` and read
back (posts, summaries, weekly trends) at `GET /telegram/today`; saving sources without a
model never fails (no-summary mode). Summaries and trend labels use a local model by default; a non-local provider is used only after you explicitly allow sending channel text to it (the page shows the provider/model). **Не подошло** with optional reason chips on a post is stored in the database. The retired CLI saved-news path (`research-feed run
--source telegram`) was removed and its interest ranking folded into this gate. The live
collection path is verified with a fake client until Telegram is authorized. [Code](../zotero_summarizer/services/research_feed/telegram_workflow.py) · [Tests](../tests/test_telegram_sources_web.py) · [CLI](../zotero_summarizer/cli/_telegram.py).

### Feedback analysis

Run `goldenset analyze-feedback` to get local descriptive reports on your labels,
predictions and coverage. Weekly scheduling is opt-in; a scheduled run that clearly never
started may retry, while an uncertain one is held. Reports never change labels or install a
model, and they do not prove that anything caused an improvement. [Code](../zotero_summarizer/services/golden/feedback_analysis/) · [Tests](../tests/test_feedback_analysis_operation.py).

## Work across devices and clients

### Offline review

Sync a working set, then read saved context and edit verdicts or notes while
disconnected. Edits stay queued on the device until the server acknowledges them; when
versions conflict, compare both before choosing. If the server is unreachable, cached
details still show even when the browser claims to be online, while a server refusal is
still an error. PDFs and new AI work need the server, and browser storage can be cleared. [Code](../zotero_summarizer/services/sync/) · [Tests](../tests/test_offline_sync.py).

### Remote access

Run `make iphone` to use the app from your iPhone or another device signed in to your
tailnet (your private Tailscale network). It reads this Mac's tailnet name and your
Tailscale login, maps Tailscale Serve HTTPS (port 443) to the app on 127.0.0.1:8000 while
it runs, and starts `serve-mobile`, which admits only requests that Tailscale marks with
your login on the exact `https://<mac>.<tailnet>.ts.net` address. Ctrl+C stops the app and
removes the mapping. Ordinary `make run`/`serve` stays loopback-only and refuses the
tailnet address. The loopback port trusts other processes on this Mac, as `make run` does;
`serve-mobile`'s default private Unix socket suits Tailscale builds that can reach sockets. There is no LAN binding or public Funnel, and revoking access cannot erase data
already cached on a device. [Code](../zotero_summarizer/cli/_mobile_serve.py) · [Launcher](../tools/serve-iphone.sh) · [Tests](../tests/test_gateway_real_transport.py).

### MCP tools

Connect an MCP (Model Context Protocol) client, such as an AI assistant, to the app's API
to use its operations outside the browser. It follows the app's consent and confirmation
rules: paper content it reads never counts as permission to Add, approve or change your
library. Similar-paper search needs a nonblank query or seed title and real semantic
matching; it never presents the reading queue as recommendations. [Code](../zotero_summarizer/mcp/) · [Tests](../tests/test_mcp_search_contract.py).

## Experimental capabilities

### Search question evidence

Opt in for one Search to have original sources checked for quoted answers to your
question before reviews are chosen; a failed request keeps the opt-in for retry. Well
supported answers may reorder recommendations, while partial or unchecked evidence is not
a "no". Results link the exact source used (PubMed Central XML or open-access PDF), and
stale evidence never stays active. [Code](../zotero_summarizer/services/search/_question_evidence.py) · [Tests](../tests/test_search_question_policy.py).

### Support comparison

`python -m tools.method_validation support --config FILE` previews the configured
comparison arms and their effective limits without calling models or writing files;
adding `--run` consents to private writes and the configured model calls. The comparison
replays decisions over frozen inputs, and models never see the ground truth. A replay
counts only if it matches its original recording; matching output hashes alone prove
nothing. Time limits stop local waiting but cannot guarantee that a remote provider stops
working. [Code](../tools/method_validation/) · [Tests](../tests/test_recorded_support_binding.py).

### Priority comparison

Explicitly run `python -m tools.method_validation priority --config FILE --run` to
compare the app's priorities with matched ML and LLM results without changing production
ranking. Inputs dated after the frozen split are refused. Missing scores or provenance stay
"unavailable" rather than invented or dropped, and failed runs produce no readout. Replays
check consistency but do not authenticate server measurements. [Code](../tools/method_validation/PRIORITY-INTERFACES.md) · [Tests](../tests/test_priority_comparison.py).

### Collection comparison

Explicitly run `python -m tools.method_validation collections --config FILE --run` to
see which existing collections a model would choose, within a frozen copy of your
collection tree; it never proposes new names or changes Zotero membership. Missing corpus
or reference support stays unknown, and "no match" requires every eligible question to be
checked. Declared version links keep held-out papers out of audits, but they are unsigned
and not proof of ancestry. [Code](../tools/method_validation/COLLECTION-INTERFACES.md) · [Tests](../tests/test_collection_comparison.py).

### Interpretation experiment

Opt into digest and Q&A variants over frozen, human-approved sources; capturing sensitive
data and inspecting it are separate actions. An optional note card shows the same
Finding/Scope/Unproven summary as Library, but experimental data never enters ordinary
reviews or exports and never changes grounding or write permissions. Failed runs record
each assigned item as failed rather than inventing answers. Adopting or rejecting a variant
requires independent human scores; passing tests or execution errors alone cannot decide
it. [Code](../zotero_summarizer/cli/_interpretation.py) · [Tests](../tests/test_interpretation_experiment_review_fleet.py).
