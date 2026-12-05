// Existing collector, batch evidence and stored review → one evidence model.
// A missing producer, an unavailable source and a checked miss are distinct.
const PUBLISHED = [
  ['prompts', 'Prompts', 'published', 'prompts'],
  ['data', 'Data', 'published', 'data_released'],
  ['protocol', 'Evaluation protocol', 'published', 'evaluation_protocol'],
  ['judge', 'Judge vs humans', 'published', 'judge_validation'],
  ['contracts', 'Contracts and schemas', 'published', 'agent_contracts'],
  ['license', 'License'],
];
const METHOD = [
  ['participants_votes', 'Participants / votes'],
  ['human_evaluation', 'Human evaluation'],
  ['models_compared', 'Models compared'],
  ['uncertainty', 'Variance / intervals', 'method_checklist', 'uncertainty', 'uncertainty'],
  ['benchmark', 'Named benchmark'],
  ['baselines', 'Baselines', 'method_checklist', 'baselines', 'baselines'],
  ['ablation', 'Ablation', 'method_checklist', 'ablation', 'ablation'],
  ['external', 'External validation', 'method_checklist', 'external_validation', 'external_validation'],
  ['repro', 'Reproducibility details', 'method_checklist', 'reproducibility', 'repro_detail'],
  ['model_sizes', 'Model sizes'],
  ['compute_cost', 'Compute / cost'],
  ['runs_seeds', 'Runs / seeds'],
  ['limitations_section', 'Limitations section'],
];
const CODE = [['repo', 'Repo'], ['platform', 'Platform']];
const KINDS = { example: 'Example', template: 'Template', released: 'Released prompts', unknown: 'Kind unclear' };
const SOURCES = new Set(['rule', 'jev', 'review']);
const EMPTY = { not_checked: 'Not checked', unavailable: 'Full text unavailable', no_match: 'Checked; no supported match' };
export const provenance = fact => ({ rule: 'Found in text · check the quote', jev: 'AI-found · check the quote', review: 'AI-found · check the quote' })[fact.source];
export const factReason = fact => EMPTY[fact.status];
export const factUrl = fact => typeof fact.value === 'string' && /^https?:\/\/[^\s]+$/i.test(fact.value) ? fact.value : null;

function promptKind(quote) {
  // Classify explicit wording in an existing match; do not infer release from a generic prompt cue.
  if (/\b(?:released prompts?|we release (?:the |our )?prompts?)\b/i.test(quote)) return 'released';
  if (/\bprompt templates?\b/i.test(quote)) return 'template';
  return /\b(?:example prompts?|prompt example)\b/i.test(quote) ? 'example' : 'unknown';
}

function oldMatch(fact, slot) {
  const quote = fact?.quote || fact?.evidence;
  if (fact?.present !== true || !quote) return null;
  return { slot, status: 'found', source: fact.source === 'jev' ? 'jev' : 'rule', quote,
    kind: slot === 'prompts' ? promptKind(quote) : null, page: fact.page, section: fact.section, asked: fact.asked };
}

function repoMatch(code) {
  if (!['own_live', 'own_unverified'].includes(code?.status) || !code.url || code.exists === false) return null;
  return { slot: 'repo', status: 'found', source: 'rule', value: code.url, quote: code.quote || code.url,
    page: code.page, section: code.section };
}

function typedFact(facts, slot) {
  return facts?.slots?.find?.(fact => fact.slot === slot && (fact.status === 'found'
    ? SOURCES.has(fact.source) && Boolean(fact.quote) : Object.hasOwn(EMPTY, fact.status)));
}

function reviewMatch(quality, slot, criterion) {
  if (!criterion || quality?.rubric?.[criterion] !== 'yes') return null;
  const quote = quality.evidence?.[criterion];
  return quote ? { slot, status: 'found', source: 'review', quote } : null;
}

function evidenceFact([slot, label, group, key, criterion], { saved, batch, quality, unavailable }) {
  const local = group && saved?.[group]?.[key];
  const checked = group && batch?.[group]?.[key];
  const explicit = [typedFact(saved, slot), typedFact(batch, slot), typedFact(quality?.card_facts, slot)];
  // The legacy data scan also matches task counts and future releases. Prefer the
  // existing batch access rule; a legacy cue alone is not data availability.
  const found = slot === 'repo' ? repoMatch(saved?.code)
    : explicit.find(fact => fact?.status === 'found') || (slot !== 'data' && oldMatch(local, slot))
      || oldMatch(checked, slot) || reviewMatch(quality, slot, criterion);
  const conflict = found?.source === 'rule' && quality?.rubric?.[criterion] === 'no';
  const repoCandidate = slot === 'repo' && [saved?.code, batch?.code]
    .find(code => ['unclear', 'promised'].includes(code?.status) && code.url);
  const looked = (slot !== 'data' && typeof local?.present === 'boolean') || typeof checked?.present === 'boolean'
    || (slot === 'repo' && ['none', 'unclear'].includes(saved?.code?.status));
  const empty = { slot, status: explicit.find(fact => fact && fact.status !== 'found')?.status
    || (looked || repoCandidate ? 'no_match' : unavailable ? 'unavailable' : 'not_checked') };
  return { ...(found || empty), label, conflict, reviewQuote: conflict ? quality.evidence?.[criterion] : null,
    repoCandidate: !found && repoCandidate };
}

export function evidenceView(saved, quality, row) {
  const batch = row?.facts;
  const readText = ['full_text', 'partial_text'].includes(row?.coverage)
    || quality?.basis === 'full_text' || saved?.fulltext?.has_pdf === true;
  const unavailable = !readText && (row?.state === 'unavailable' || saved?.fulltext?.has_pdf === false);
  const map = specs => specs.map(spec => evidenceFact(spec, { saved, quality, batch, unavailable }));
  const published = map(PUBLISHED);
  const method = map(METHOD);
  const code = map(CODE);
  const facts = [...published, ...method, ...code];
  const status = unavailable ? EMPTY.unavailable
    : row?.state === 'queued' ? 'Evidence check queued'
      : row?.state === 'running' ? 'Checking evidence'
        : facts.some(fact => fact.status === 'found') ? 'Matches to check · dashed fields are not established'
          : readText ? EMPTY.no_match : EMPTY.not_checked;
  return { published, method, code, status };
}

export function frontValue(fact) {
  if (fact.status !== 'found') return '—';
  if (fact.slot === 'prompts') return KINDS[fact.kind] || KINDS.unknown;
  if (typeof fact.value === 'string' && !factUrl(fact) && fact.value.length <= 60) return fact.value;
  return fact.source === 'rule' ? 'Found in text' : 'AI-found';
}

export function authorsView(authors = {}) {
  const affiliations = authors.affiliations || [];
  const hIndex = typeof authors.max_h_index === 'number' ? authors.max_h_index : null;
  const confident = affiliations.length > 0 || (hIndex != null && hIndex >= 20);
  return { affiliations, hIndex, confident, confidence: confident ? 'high' : 'low' };
}

const AI_REASON_MESSAGE = {
  ai_disabled: 'AI is off in settings.',
  offline: 'Offline: AI TL;DR unavailable.',
  generation_failed: 'Could not make the AI TL;DR.',
  call_cap: 'Generation limit reached for this paper.',
  daily_token_cap: 'Daily token limit reached.',
  circuit_open: 'Generation paused for a while after errors.',
};

export const aiReasonMessage = (reason) => AI_REASON_MESSAGE[reason] || 'AI TL;DR is unavailable right now.';
