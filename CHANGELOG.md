# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Current behavior lives in [docs/features.md](docs/features.md); history only.

## [Unreleased]

- Today’s evidence pass can ask the configured local shim about checks Jev could not settle. A positive appears on the card only with a quote located in the paper.
- Today preparation reviews missing papers in the first 15 cards before other feed picks. Startup gives that slice priority over library prewarm; reviews you request still go first in the queue.
- When the model shim refuses a feed item for budget, queue or readiness, `feeds serve` waits until its next tick instead of exiting. The legacy backlog drain stops and reports the reason, leaving refused items unread for retry.
- A SQLite lock while preparing a review’s Zotero note proposal no longer skips the paper presentation rebuild or marks the saved review as failed.

- `deep_review_context_window_tokens` enables whole-body review on non-lean OpenAI-compatible routes, including loopback shims; changed route/prompt inputs mark reviews outdated. Quality grades need four assessed checks (all for shorter rubrics).
- Claim splitting protects list labels, initials and abbreviations; mixed duplicate verdicts force rechecks. Corrections retain and reverify required fields; reference stripping recognizes wrapped citations.

- Deep review keeps a completed quality grade when the advisory overstatement or shadow claim check fails. Transient errors in those checks get one short retry; an unsuccessful check is marked separately from a completed check with no findings.

- Review grades require four assessed checks (or all checks for shorter rubrics). Unsupported positives never count; partial reads also require evidence for negatives. Partial input is labelled without a coverage percentage, and a missing-PDF retry cannot erase a retained review.

- New deep reviews omit an equal-valued metric comparison unless the source reports results for both named systems; thresholds are not results. The rest of the review is still checked, and the omission is recorded in its verification audit.

- When a card refresh cannot read the paper, its saved evidence stays visible; opening and generating the same card share the facts refresh.

- Browser fetch no longer accepts known access-block pages as papers. Review text removes more reference lists without cutting off appendices, rejoins confirmed numeric table rows, and wraps saved web articles at word boundaries where possible.

- Automatic brief rendering no longer retries a failed build every tick; it waits six hours (a bot-challenge page was fetched 17 times in a day).
- Web articles with an emoji (for example ⚡) no longer fail the whole article download; emoji are dropped from the saved text.
- Today’s retry cooldown check no longer loads stored rejection details on each poll. The local failure report still shows the full details, and Today’s ranker IDs and ordering are unchanged.

- Today’s opt-in comparison no longer credits either ranker when saved-paper scores are unavailable or the orders match. The local report excludes shared and uncredited picks and warns when over 20% of shown pending cards are uncredited.

- Today reads `today.ranker` from `goals.yaml` at startup, including `make iphone` launches. `ZS_TODAY_RANKER` still overrides it, and the default order is unchanged.

- Today can opt into a blind comparison of its two goal-based orders on pending papers. The local exposure log records which ranker picked each card; `tools/interleave_report.py` joins those picks to normal verdicts. The default order is unchanged.

- Today can opt into `ZS_TODAY_RANKER=goal_lib_v1` to combine goal similarity with similarity to saved Zotero papers. Reviewed-paper tiers and the default order are unchanged.

- Today marks grade D and flagged grade C reviews without hiding them for quality. Feed ticks stop writing automatic quality labels by default. `ZS_QUALITY_GATE_MODE=hide` enables the narrower rule; existing labels are left in place.

- Deep review waits for slow replies without resending the same request and skips a local thinking correction only if the exact same correction already failed. The journal records counts, not text, for unusually long replies.

- Deep review drops only reading targets or writing reasons that contain numbers absent from the source, then verifies every remaining claim. If no reading targets remain, it withholds the reading recommendation.

- Deep review keeps the verified digest when bounded repair cannot ground only the writing reasons. It marks those reasons as withheld, retains low friction, and leaves moderate or high friction unassessed.

- Today rereads queued and running cards when an evidence run ends. Cards whose PDF text was read say “Checked by rules only” when a hosted check could not finish, instead of “Full text unavailable.”

- Today and startup skip repeated source rejections for six hours (configurable), even after restart. Today cards show why; Generate review can still retry immediately. Timeouts and connection failures are not saved.

- Failed reviews now retain short rejected claim fragments and numbers absent from the source selection in the local triage database. A read-only report counts failures by kind and field and shows their stored details.

- Today evidence labels AI-found results separately from literal matches. Tap an AI-found icon to read the question and paper quote; about half the sampled AI quotes supported the claimed fact.

- Model journal: keep local, time-limited decision records for Today evidence and paper review, including Jev abstentions. Export decisions joined to owner labels without storing full paper text or rendered prompts.

- Today has a collapsed blind spot-check of up to ten gate rejects per day. Ratings never add to Zotero; a separate API summary estimates wanted rejects and reports a labelled-kept proxy recall with coverage and a bootstrap interval when enough ratings exist.

- Today: optional evidence pass for Published, Method and Code, with PDF quotes and unknowns. Runs after triage or on request, off by default; Jev requires its own opt-in and budget. Evidence does not change order, grade or Add eligibility.

- Today: full cards for papers waiting for review, with must / should / could saving without adding to Zotero. Analyzed papers come first; **Show more** reaches the full pool, header counts explain exclusions, and older papers can be browsed separately.

- Today: **Triage backlog** shows the current step, papers scored and elapsed time. It checks feeds once and runs Today preparation work once per drain, instead of repeating it every batch.

- Dev: hard import cycles fail `make lint` (`deadcode cycles`); the `storage` cycle is gone — DB path lives in `storage/db_core.py` (`set_db_path`, `resolve_db_path`; `repositories.DB_PATH` removed); dead dimension-override API removed, table kept; two complex functions split.
- Obsidian: `zotero-summarizer candidates <note.md>` offers up to 10 saved papers for a note — local-model query and «useful?» filter (91 % relevant vs 72.6 % unfiltered on 19 notes), deep-review grade D dropped; read-only JSON for the vault button
- Library hygiene: every app Add (Search, Today, Feed review) first looks for the same paper (DOI, arXiv id, title+year) and links it instead of creating a copy; Search Add and Apply approved now attach an open-access PDF; Jev files a new Add into topic collections (`topic_filing_enabled`, tree in `data/topics/tree.json`).
- Fixed: macOS mobile serving routes SPECTER2, the local cross-encoder and goal-summary embeddings to CPU to contain reproduced MPS driver growth; ordinary serving and other platforms keep automatic device selection, and health reports the effective `cpu`/`auto` policy.
- Search: `zotero-summarizer similar "<query>"` runs the Meaning search without the server; a Zotero-locked database no longer hangs reads forever — the copy waits 2 s, then serves the old copy marked stale.
- API surface removed (no caller in the app, MCP, CLI or tests): `GET /api/daily/pipeline`, `GET /api/library/review-feedback/export`, `POST /api/library/review-feedback`, `GET /api/feedback-analysis/runs`, `GET /api/library/review-fleet/calibration`.
- Paper read: a page built while the saved review is outdated now says so (one line on the page and a non-blocking `review_outdated` audit finding) instead of silently lacking the brief and digest.
- Review: «What they propose» (problem → proposal → result → conclusion + caveat) now sits in the verdict card and the HTML hero; every digest text field follows short-prose writing rules (one idea per sentence, terms explained, claim strength as stated, no TL;DR or abstract echo); Assessment no longer repeats the study rail; each reported metric now names who is compared with whom, on what, and what each scored (HTML digest lists them under «Metrics»). «How it works» is one fold (method-card steps, then Methods and Limitations; a card that cannot be grounded shows a quiet note instead of an error; the digest `methods` text is up to three short sentences). Saved reviews show «Outdated review» until regenerated.
- Today: a must / should / could pill now also adds the paper to Zotero (one attempt; with Zotero open the Add waits and the toast says so); Undo withdraws only the decision — an item already added stays in Zotero and the toast says so.
- Today: a decided card now leaves the shortlist and one 8 s Undo toast (with the matching reason chips) replaces the on-card Decision/Undo/Reason block; parked Adds appear only in the “N papers wait for Zotero” banner; “All caught up” when every paper is decided.
- Today: a saved decision whose Zotero Add is parked now says Zotero must be closed and links to Ops › Feed review; the banner reads “N papers wait for Zotero” and the 3 s polling stops; Undo also releases the parked Add.
- Library: list shortcuts no longer act behind an open confirmation sheet; Add to collection and Mark read now ask before writing to Zotero.
- Changed: Library on a phone starts higher — no subtitle, tabs in the title row, one status row with a small Library jobs control, one Order row (shares line behind ⓘ), Your must read shows 2 rows.
- Library: Back from the full review page now scrolls the list to the open paper's row (also past the first 60 rows and in the Decided group); an off-screen row lands in the top third of the screen.
- Library → Read next: grouped «Your must read · N» (3 rows + Show all) / «To decide · N» / collapsed «Decided by you», also offline; new row (signal line, AI summary, one state label); the per-row ℹ, «Why here» and Confirm/Override card are gone (the suggestion is a quiet chip).
- Library: the Why filter, duplicate Clear buttons and Find / Review queue captions are gone; «Select & label» is now «My verdicts» (its filter pills use the shared vocabulary; overwriting a verdict saves with an 8 s Undo toast or `z`, no confirmation).
- Phone navigation is a single row; Settings and Ops moved behind ⋯; every page has exactly one heading.
- «Open full review» in the paper detail opens the paper page in the same tab without building the artifact and Back returns to the exact Library URL.
- Library: tapping a paper opens its detail in a full-screen sheet (phone) or a split view (wide screen) with ‹ › and `?open=` in the address; closing returns to the row and an unsaved note asks first.
- Library: verdict bar in the paper detail with auto-advance to the next undecided paper and an 8 s Undo toast; a verdict updates its row in place instead of re-reading the queue; a batch of verdicts has one Undo.
- Library: keyboard for Read next (`j k 1–4 z Enter Esc /`) — works right after a click on a row, one verdict per key press, silent in text fields.
- Library shows one status line (offline, load error, scoring, summary) and one message per empty list instead of stacked banners; errors announce as alerts and name their severity in words; `not scored` counts the whole queue.
- Library: Rescore, Send to Zotero…, Fetch missing PDFs… and Deep-review top picks sit in one "Library jobs" panel under the status line; results show in the status line, and a running PDF fetch resumes when the page is reopened.
- Library: Send to Zotero and Fetch missing PDFs always ask in an on-page sheet (count, backup line); a running Zotero opens a second sheet; the Send receipt shows backup path, failed and skipped counts and turns to a warning on failure.
- Library: one Filter sheet replaces the Browse & filter drawer — searchable Collection/Tag that apply at once, Rigor, Goals, Code and Model guess chips (`Not reviewed` bucket), Show read; search text and filters are in the URL, a `Go` button, applied filters as chips with one `Clear all`.
- The «Remove»/«skip»/«Trash» verdict is now named «Not interested» everywhere; verdict pills stay on one row on phones.
- Fixed: Library meaning search with the corpus off no longer shows the whole queue under «exact text matches»; the query also filters read papers; the 50-row cap is visible («Top 50 by meaning»).
- Fixed: Library reflects an already-running review-fleet run when the page opens. The My verdicts hint no longer claims a verdict retrains the model.
- API: POST /api/golden/verdict accepts optional `surface`; reading-queue rows carry TL;DR, read decision, minutes and code-link flags (display only).
- Items the app adds to Zotero: a feed's whole author list in one string now becomes one creator per author (and no creator name exceeds 255 chars), so Zotero sync no longer rejects them («creator name … too long to sync»). Items already stored are repaired separately.
- Conferences tab (ASCO 2026): you list conferences in `data/conferences/config.yaml`; **Update** (after «≈N requests» is shown) downloads the Crossref list; Late-breaking, then all abstracts with title search; abstracts stay local, outside the paper pool; no scoring, no model.
- Conferences: AACR (with abstract text), ESMO and ESMO AI (titles only, badge «title only») join ASCO; **Import abstracts…** merges your own CSV/XLSX (number, title, authors, abstract, doi, session) offline and survives an Update.
- Paper page: «How it works» card (core idea, compared against, what's new, reuse) built on request; every row is tied to a quote found in the paper; «Novelty N/5» is no longer shown.
- Library: one **Order** list replaces Sort by + Order — presets (Balanced, Relevance, My goals, Rigor first, Custom) and Zotero fields with a direction arrow, one shares caption, ★ legend in ⓘ; presets are disabled with a reason during search/offline; «Why it's here» in the opened paper.
- The A–D letter is shown as «Rigor» (was «Quality»: it is the share of checks met): tile, Library filter, Read next «Rigor first», Today chip, feedback part. An A is green only with no critical gap or automatic warning, else grey «checklist only — reason». Display only.
- Feedback analysis: `result.json` omits null event keys (absent = null) and lists only repeated `content_multiplicity` groups, so a report on live-size data (68.3 MB) fits the 64 MiB cap again (57.6 MB); no field dropped, older runs read the same.
- Labels (#24): a paper labelled under both its feed key and its Zotero key trains once, on its latest verdict (both rows stay stored); relabels across the two keys log `changed` (with `post_read` after a published review); Refresh labels never overrides an in-app verdict, creates no duplicate row, keeps the app's proposal snapshot, and lists differing Zotero tags (`user_labels_differing`); feedback analysis flags log entries for unknown items (`unknown_item`).
- Reviews: a paper whose fetched text is a bot-check / «Access Denied» / paywall page (Cloudflare «Performing security verification» etc.) no longer gets a grade, writing friction or concerns — it says «Source text not readable» and can be retried; stored reviews are cleaned on display, no regeneration.
- Weekly selection (Q376): no repeat of a post from the last 3 digests or marked Done, only posts of the last 14 days, no «why for you» on a text-less post, goal match ignores «and»/«for»/«the»… and picks the best goal, trends skip posts with a legal ad marker (#реклама, erid).
- Weekly: an opened trend has «Load discussions» (asks first, per press): reads the comments of up to 12 of its posts with replies through your Telegram session, no model; waits out a Telegram rate limit; shown in a collapsed «Discussions» block with «Telegram ↗» links.
- Weekly: a discussion card links to its original post («Open in Telegram» in the meta line, replacing «Open post» under Details) and each comment of a public discussion group to the original comment («Telegram ↗»); nothing is shown for private groups or digests stored without permalinks.
- Paper page: «Give feedback» mode — tap a part of the review, pick reasons + a note; each save keeps the text shown, the paper text and a PDF copy in `data/review_feedback/`; `review-feedback list|check` CLI. Next start adds schema v20 (backup first).
- Weekly trends show where they come from: an always-visible line («12 posts in 6 channels this week · @a, @b and 3 more») and, opened, their discussion cards as links to the card on the page («2 of 4 posts have a discussion card»). The ⓘ note no longer claims a 72-hour window.
- Review concerns: near-duplicate flags next to a grade are merged (longest wording kept) and a «no code / no data release» flag is dropped when the code was found — also for stored reviews, no regeneration; grade and band unchanged.
- Figures: a feed paper whose PDF the app already holds now offers Figures, built from that file with no download; the «Save figures to Zotero» button is hidden for feed papers (they have no Zotero item).
- Library, paper page and brief button say «The app is busy — try again.» (not «needs the Mac») when the server only answered with an error, and «Checking the connection…» before the first answer; the text follows the connection without a reload.
- Browser PDF fetch: a request the browser already dropped («Invalid InterceptionId») no longer fails the fetch, and a fetch that hangs is cut after 10× the fetch timeout (≤15 min, default 10) — it kills that session's browser, releases the lock and counts as an ordinary failure.
- Today: a shortlist card the server can no longer match is released instead of showing «1 paper is still being added» forever; a dropped proxy connection no longer fails a paper's background PDF fetch after every restart, and such papers are not counted as «still being analyzed».
- Ask without a Zotero PDF: Ask reads the PDF the Mac already holds (Zotero file, brief build, or the file its full-text review read); feed papers show «Not in your Zotero library yet» instead of failing tags with «Item not found»; a running sync no longer says «Tag changes need the Mac».
- Paper card (#311): the method icons and legend follow the paper's own review (yes/no) where one exists, so they no longer contradict it; the facts scan keeps appendices after the reference list; the AI card is told only the flags the scan found and never an absence it could have missed.
- Paper review at a glance (#308): one card (paper page, Library row) leads with what the paper does, the verdict line, grade with a check bar, the key metric as a number, a strength and a weakness; Assessment opens second as a data→method→baselines map; the TL;DR `Code` line gives way to «Not found».
- Today: a line «N papers waiting for Zotero sync» under the title when Zotero has not yet uploaded papers in your library (missing on the iPad until it does); hidden at 0 or when Zotero is unreadable; the app only reads the count.
- Search (#310): the AI now writes real keyword queries (2–4, with synonyms) and one natural-language query from your topic instead of sending it as typed; the OR bag needs a topic word; sources that return nothing now say why (rate limited, request error, not configured), including OpenReview.
- Today (#309): the card title opens the full review (publisher page = quiet «Source ↗»); a regenerating card shows step, elapsed time and queue position; «New shortlist» shows a pending state and «N new papers» / «Same papers — nothing new since …».
- Research-feed Markdown report reads like the Weekly page: near-threshold rejects show plain gate rationales and project-use notes spell out status tokens («not applicable»).
- Code-health scan (#301): deadcode-audit now also scans `frontend/src` (JS/TS via oxlint; `make scan` gains a Python + JS/TS quality section) and `make scan-overlaps` runs the two-pass embedding overlaps; the unused `DEFAULT_SORT` import and the duplicate `fetch_trashed_guids` are gone.
- `research-feed run` no longer looks hung (#302): it says how many new papers it is screening with the AI model and prints «screened 40/432 (2 failed) · 3 min» to stderr every 10 papers; `--cached-only` skips screening.
- Long papers in Triage (#284): a remote provider reads the whole paper in one call (its window, as deep review); longer sources (>80k chars on local) map chunks (parallel on remote, serial on local; same map step as deep review), and a cancelling job says «Stopping after the current AI call finishes…».
- RSS refresh counts (#285): a story served by several feeds keeps its first feed instead of flipping on every fetch, and GitHub release notes no longer change per fetch (expiring image tokens dropped), so a repeat refresh reports 0 updated; «unchanged» now counts items, not feeds.
- Settings connections (#281): «Connect provider»/«Load models» on an address and authorization that is already saved reuses that connection (no more duplicates); provider status re-checks after a save instead of showing a stale «✓ Provider reachable»; a briefly busy settings file waits ≤2 s, then says «Settings are saving — try again in a moment».
- Slow server vs. absent server (#282): a request timeout or 502/503/504 now shows «Server is busy — retrying…» and keeps retrying; «Server unreachable» when the connection is refused, the device is offline, or 3 timeouts in a row get no answer; Today no longer says «AI not connected» after a failed or timed-out status check.
- Plain wording (#277): digest reproducibility rationale (page and Markdown), search «What was searched» source names («OpenAlex · keyword search»), and Pending apply result («6 changes applied.»).
- Search clarity (#274): «Reviewed N of 10» while reviewing, plain per-source «What was searched» lines (results / not available right now / «Some sources failed»), HTML entities and heading breaks in abstracts and titles, one «Published article · Crossref» chip.
- Find new relevant no longer fails with «Seed context changed; reload discovery» (#275): the discovery fingerprint ignores the constantly written `corpus_cache.db` file marker and changes only with the seed's own data.
- Busy database and Ask (#269): a locked database answers 503 «The app was busy; try again in a moment.» (quiet retry ×2) instead of a 500; Ask on a paper without a PDF fails at once with plain wording and no Retry; triage errors read «The model did not answer in time» / «The database was busy; run again»; editors say «The app is busy» (not «need the Mac») when the server merely errored.
- Plain-words fixes (#270): «Not interested» everywhere with readable priority bins, «Saved to Zotero» / «will be written when the Mac is connected», no journal/DOI prefix in abstract previews, no mid-sentence red-flag fragments or licence quotes, no «Outdated review» flash, folded duplicate Pending rows with local times.
- Review output cut off (#268): a digest/verifier call that hits the output limit is re-run once with a doubled output budget (≤32768) and recorded in the lineage; failure banners say why in plain words (cut off, connection dropped, no answer in time) instead of «Inspect the attempt error».
- Ask this paper no longer abstains on papers whose PDF text hides soft hyphens or zero-width spaces (e.g. NEJM AI): quotes are matched ignoring them, and «verified quote» is shown again (#271).
- Today, offline and conflict wording (#265): plain «still being added» banner; a paper with a review no longer flashes «needs a review» after Add/verdict; offline paper pages say «You are offline — AI review needs the Mac»; conflict banners show the paper title (feed-key titles now resolved) or «this paper»; Keep mine refreshes the open note.
- CLI errors and progress: `research-feed view` on a missing report, offline `prefetch-models` and a missing model cache give one-line errors or an empty inventory, not tracebacks; `doctor` says «Local model not tested» instead of «failed»; `calibrate` prints per-paper progress.
- Weekly/RSS wording (#264): «Dataset provenance» not the raw key, «1 card», capitalised Not-a-fit chips, readable «Last checked» and Markdown range; RSS refresh no longer rewrites identical items, so re-fetched feeds count «unchanged».
- Library, Setup and AI approval read plainly: no glued abstract text, «Papers the model is unsure about» / «Not interested» labels, `/setup` shows the current state, and AI models has an explicit «Approve this connection» button.
- Paper page and Today read plainly: «Loading today's papers…», «← Back», no raw item keys in Ask errors, one wording for verdicts, plain checklist/legend text, repeated red flags merged, bottom bar no longer covers text.
- Search and Find similar read in plain words and fit a 390 px screen: no sideways scroll, no raw HTML in abstracts, readable source and status labels, the saved query shown.
- Reviews you ask for no longer wait behind background work (#251): Generate/Regenerate and Add start before Today preparation, prewarm and fleet reviews (`queue_ahead` in review status); Search reviews 4 papers at a time, not 14 in a row.
- Search and Pending clarity (#299): «What was searched» rows read «Must mention (title/abstract)», «Filters» (AI-suggested vs confirmed by you) and «Needs your confirmation: …»; Pending folds re-queued versions of one note (same title) behind «N older versions».

### Added

- CLI/MCP (#249): busy-port `serve` and `feeds select-daily` exit promptly; bad `--inspect`/recipe/snapshot → one line, exit 2; `restore-model` says to restart; MCP `search_papers` ~10 calls instead of ~770; synthetic experiment examples (`python -m tools.method_validation.examples DIR`).
- RSS, Settings and offline wording (#248): plain feed errors, "Added N new feeds" and "Nothing new" refresh summaries, host-only feed rows, paper-named sync conflicts, one approval hint, iPhone home-screen icon.
- Background processing (#219): Settings task for papers reviewed at once (8), calls per paper (2), feed catch-up days (7) and pages per feed (10); saved to goals.yaml only when changed from the default.
- Checklist engine (#147): Settings choice Off (default) / Local / Cloud. When on, an external checklist model answers up to 5 checklist items (code/data, uncertainty, ablation, baselines, outside validation) with a verified evidence passage; unsure or failing cases fall back to the language model. Local = your own server address, not validated; Cloud sends paper text externally.
- Your decisions (#47, #218): Ops → System analyses your accumulated verdicts (what changed, agreement with saved predictions, per-class ranges, data gaps) with “Run now”; also weekly with the feed daemon (switch in that card). Read-only: labels and models never change.
- Review depth (#143): Settings choice Thorough (default) or Fast. Fast turns off the digest model's reasoning and runs the rubric once: writing step 50–75% quicker, but wording changed on 3 of 4 test papers and 1 grade changed. Other-depth reviews show as outdated.
- Paper page: **Evidence** fold (#40) with the verbatim quotes behind each verified claim, grouped by field (read-only `GET /api/library/review-audit/{key}`); summary card with verdict, why, read first, code row; sticky verdict bar; collapsible sections.
- Today (#37, #124, #151, #159, #163, #165, #172, #183): one column, one «New shortlist», per-card must/should/could/skip with an Undo toast and reason chips; «Not reviewed yet» shelf; outdated reviews get a badge + Regenerate; «k of n checks».
- Cards (#98, #108, #114, #127): AI card with TL;DR, key result, novelty/code/h-index strip and one plain why-line naming the goal; ≤4 labelled bullets, English UI; generated ahead for Today's top-15 under per-paper and daily caps and a circuit breaker.
- Zotero note (#152): carries the whole review: digest fields, rubric with quotes, k of n checks, red flags, overstatements, type, goal board, code link, section lines, verification. Writes still follow approval and a backup.
- Paper types (#169, #180): `experience_report`; stricter position-paper checklist; «type uncertain» graded by the generic checklist.
- Telegram (#99, #112, #119–#126, #128, #157, #167, #170, #174, #184): one «Check channels» job with progress and remembered consent; whole discussions read; comments load on tap; one line per key comment; «Disagreement» only when detected; trends; archive by date; feedback chips + note.
- Local model Test checks memory first (#117): reads RAM/swap and model size, sends one ≤16-token prompt only if safe, otherwise returns `memory_insufficient`/`swap_nearly_full`/`model_size_unknown` with numbers.
- Today logs what it shows (local `data/today-exposure/`; off: `ZS_TODAY_EXPOSURE_LOG=0`) and adds up to two marked “Random check” papers per day (`ZS_TODAY_EXPLORATION_SLOTS`). Ranking: goal-text cosine (`ZS_TODAY_RANKER=composite_v1` restores the old order).
- Search and discovery: targeted Search over arXiv/Europe PMC/OpenAlex/Crossref/Semantic Scholar, find-new-relevant for saved papers, Related links, Weekly paper-gap review, optional question-evidence retrieval; opt-in offline comparisons.
- Offline PWA review on iPhone (Tailscale HTTPS or private socket): working set, queued saves/notes/questions, conflict choices, ordered sync; Ask grounded questions about a paper with quotes.
- Deep review features: map-reduce digests, parameter extraction, code-repo links, figure attachment, review notes mirrored to Zotero, one-tap Confirm/Override on proposed verdicts; review fleet with university browser access for gated PDFs.
- Setup and deployment: first-run setup (local, hosted or no LLM) validated by Doctor; deployment profiles with opt-in “Calibrate to my setup”; `ZS_AUTOMATIC_GATE_UPDATES=0` pins a retained model; local weights run from another volume with bounded batch/KV size.
- Sources: PubMed (with PMC full text), HackerNoon and flagship-journal feeds; Pending Changes keyboard navigation; Telegram as a source with one-time terminal authorization.

### Changed

- Today preparation and Generate review skip the goal board. Use **Show goal board** on a reviewed paper to build it. Saved reviews keep their existing freshness status.
- Ops wording (#246): a note made for another Zotero library says so (header pending count refreshes after Apply/Reject); retrain text matches the restorable model history; plain model-card, readiness and Gate-rejected labels.
- Weekly digests in plain words (#247): date ranges, “Worth a skim”, sentences instead of snake_case flags and raw gate scores, project use said once, link-only Telegram posts titled by their first text line, “2 comments” labels.
- UI noise leftovers (#237): plain Ops pending-changes copy, one chevron for every disclosure (no native ▶), shared label style on paper-page rail headings, 8 px shorter iPhone nav.
- Field repair (#191) tries a fast attempt without reasoning first and escalates once with reasoning only if the field is still rejected (repair call ~10 s instead of 17–89 s); a field emptied by repair is listed as not established; lineage records rejected fields.
- Calmer pages (#227): the paper verdict is on the first iPhone screen (long author lists fold to `+N more`, facts under the verdict, one-line outdated note); Today shows «Quality A», hides feed codes; Library hides raw HTML and folds explainers; no weight ≥600 anywhere.
- Calmer Settings (#230): each provider failure and address is shown once (rows say «Not reachable»; reason on AI models, addresses under «Providers and status checks»); Needs-attention lists only open issues; short «Change» actions; repeated notes folded; Forest checkboxes.
- Paper card facts (#231): the icon row shows only the facts that were found (one row on iPhone); with none, one quiet line instead of 11 empty circles. “more” still lists every checked fact.
- Dead-code, duplication and overlap checks now run through deadcode-audit, always on its latest main (`make lint`/`make install` refresh it; offline falls back). Diff gates run at pre-push and in `make lint`; the local scripts and allowlists are gone (#223).
- Whole paper body in review (#136): every judging stage reads the whole body minus references, boilerplate and page furniture (256k window; longer papers are split and merged). Prompts grow up to ~2.5× on long papers; existing reviews show as outdated.
- Deep review speed (#135, #137, #141, #180): quality layers run beside the digest, light calls no longer reason, section one-liners build on open: −2…−5 calls per review; grade, band and goals unchanged on 4 test papers. The claims check and the overstatement check stay two separate calls (#134).
- Review fleet (#193): 8 papers at once × 2 calls each (was 4×4): 8 test papers in 324 s instead of 668 s, no rate-limit errors. `quality_review.fleet_papers`/`calls_per_paper` = 0 restores the old split.
- Review repair (#130): a digest field the verifier cannot ground is repaired by one call, else shown as «Could not be grounded · Regenerate»; the review is kept. Only required fields (TL;DR, read-why, key findings) still fail it.
- Goal board and overstatements (#187, #194) only inform: shown as badge and flag, never change a verdict, read decision or Today eligibility. Proposal confidence drops only for an `uncertain` quality band.
- Owner verdicts store the app's proposal at decision time (#224, migration v18 `label_verdicts.proposal_json`); feedback analysis reports app-vs-owner agreement. Auto quality-gate verdicts are no longer training labels (#111).
- Feeds keep every entry (#161, #217): arXiv queries are paged back to a per-feed watermark (`feeds.backfill_days` 7, `max_pages_per_feed` 10); “Incomplete fetch” shown when cut off. Cards show the last author's h-index.
- Settings: saved-first AI connections (Connect, catalog or manual choice, impact preview, explicit Use); one table of which model runs each step with median time and status; scoped saves; article selection/RSS lives in Today and Telegram.
- Today separates relevance from AI evidence; feed papers need a current full-text review before Add or a positive feed label; the daemon no longer auto-adds or rejects picks. Today and Library read as terse decision cards with readable counts.
- Review quality: grades come from a validated deterministic checklist, keep idea/evidence/writing separate and cap advice for weak evidence; verification checks critical criteria against source context and runs against the original paper only.
- Writes are safe: Zotero note/tag writes and raw RSS read-state updates back up first; pending changes reject as one transaction; remote or local model operations need explicit consent and a resource envelope.
- Search constraints need your confirmation; library membership stays unknown when it cannot be checked. Weekly (#128) is English with one status line and terse Telegram gists in the chat's language.
- Make: bare `make` shows help; `make install` and `make run` (rebuilds a stale UI); `make iphone` maps Tailscale HTTPS. Compact app chrome, gzip for JSON/static over 1 KB, `/` opens Today.

### Fixed

- Find similar papers no longer marks its AI check as stale after unrelated background work.
- Zotero (#254): applying an `upsert note` replaces the paper's earlier app-written digest/verdict/My-notes note in place, including legacy ones whose marker was HTML-escaped, and trashes extra owned duplicates, so one note per paper.
- Connection approval (#244): an approved server stays approved across unrelated Settings saves, other providers' key saves and Telegram edits; it expires only when that provider's address/auth or its own key changes (one re-approval for older approvals).
- Reviews (#242): web articles with non-breaking spaces or soft hyphens now render to PDF; heavy pages no longer fail on the browser proxy's connection cap; concurrent reviews wait for the browser instead of skipping it; Today preparation starts ~30 s after launch.
- Find similar (#216, #225): works for feed-only papers too, sits right under the review, shows progress, drops the paper itself from results; library membership is cached until the library changes (/discover p50 1.1 s → 0.13 s).
- Outdated-but-valid reviews (#116) keep the card recommended, accept verdict and Add for the same PDF, and show an «Outdated review» badge + refresh instead of a blank panel; review identity tracks only inputs that shape content.
- Model Test (#101) keeps the true local memory-safety reason; connection approval is told apart from network failure with exact-connection recovery; setup cancellation or credential changes invalidate stale Ready.
- Telegram live collection (#99): bare auto-linked domains no longer void a fetched page; posts carry `replies_count`; the gate scorer loads SPECTER2.
- Owner relabels of an auto quality-gate hide keep no machine comment on your `user` row; Trash/Add toasts report pending sync and label errors; double Add no longer duplicates; Search/Related results are deduped.
- PDF and full text: browser-like User-Agent for open-access PDFs, bioRxiv/medRxiv `.full.pdf` fallback, Cloudflare and paywalled PDFs via the browser rung, text-only snapshots kept apart from publisher PDFs.
- Figures: stale renders show «Rebuilding figures…» or «Rebuild»; Figures and Tables are listed separately. Number normalisation and line-break artifacts no longer falsely reject sound claims.
- Deep review no longer polls forever on a stalled response, retries once on malformed replies and reports the real failure; malformed saved rows give per-paper errors; missing values stay unknown, not zero.
- Mobile: banners wrap, tabs wrap on narrow screens, 320/390 px reflow, offline Generate disabled; page layout polish (#124–#126 follow-up). RSS refresh rotates feeds; Retrain no longer double-runs; prestige no longer claims `h=0`.

### Removed

- Telegram: the duplicate CLI «saved news» pipeline (`research-feed run --source telegram`, `run_saved`, `TelegramNewsVerdict`, v1 reports), and the dead `conversations` path; the Re-label Audit page; Today's per-card Quality expander; legacy `llm.draft_model`/`refine_model`.
- `make api`, `make ui` and `make ui-build` (use `make run` or `make dev`); `serve --no-kill`: it reports the bind error instead of stopping another process; `docs/benchmarking.md` is local-only.
### Fixed

- Readable labels: Weekly saved digests show date ranges, the Telegram sign-in command includes `zotero-summarizer`, `research-feed run --cached-only` names papers by title and exits 0 for uncached ones, Pending changes use plain action names and drop the internal band.

