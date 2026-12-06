// Pure view-model helpers for the paper card (Todo #98, icon strip #124, English #127):
// map the card service's facts + AI fields onto small icon states and plain English
// labels. No fetching, no JSX — data → {icon, state, label}, so the component stays small.

// Today separates literal (`present`), `ai-found`, and review-only positives.
// `unknown` means no full text was read or the fact wasn't checked, not "no".
// Each row: [id, icon, name, label-if-present, label-if-absent, facts-key].
const PUBLISHED = [
  ['prompts', 'prompts', 'Prompts', 'Prompts published', 'No prompts found', 'prompts'],
  ['protocol', 'protocol', 'Evaluation protocol', 'Evaluation protocol described', 'No evaluation protocol found', 'evaluation_protocol'],
  ['judge', 'judge-vs-human', 'Judge vs humans', 'Judge validated against humans', 'No judge-vs-human check', 'judge_validation'],
  ['contracts', 'contracts', 'Contracts & schemas', 'Contracts and schemas published', 'No contracts or schemas found', 'agent_contracts'],
  ['data', 'data', 'Data', 'Data published', 'No data found', 'data_released'],
];
const METHOD = [
  ['baselines', 'baselines', 'Baselines', 'Baselines included', 'No baselines found', 'baselines'],
  ['ablation', 'ablation', 'Ablation', 'Ablation included', 'No ablation found', 'ablation'],
  ['uncertainty', 'uncertainty', 'Uncertainty', 'Uncertainty estimated', 'No uncertainty estimate', 'uncertainty'],
  ['external', 'external-validation', 'External validation', 'External validation included', 'No external validation found', 'external_validation'],
  ['repro', 'reproducibility', 'Reproducibility', 'Result reproduced', 'Reproducibility not shown', 'reproducibility'],
];

// The paper's own review checklist (`rubric`: key → yes/no/na) outranks the card's text scan:
// yes → present, no → absent; na or a missing key → null (the caller falls back to the scan).
const RUBRIC_STATE = { yes: 'present', no: 'absent' };
const rubricState = (rubric, id) => RUBRIC_STATE[String(rubric?.[NOT_FOUND[id]?.[0]] || '').toLowerCase()] || null;

const unknownLabel = (name, today) => `${name}: unknown (full text not read${today ? ' / not checked' : ''})`;
const explicitState = (fact, canRuleOut) => fact?.present === true ? 'present'
  : fact?.present === false && canRuleOut ? 'absent' : null;

function positiveDetails(fact, state) {
  if (state !== 'present' && state !== 'ai-found') return {};
  return { quote: fact?.quote || fact?.evidence, asked: fact?.asked, source: fact?.source, page: fact?.page, section: fact?.section };
}

function positiveState(state, fact) {
  return state === 'present' && fact?.source === 'jev' ? 'ai-found' : state;
}

function matchFact(saved, checked, review, { unknown, batch }) {
  const local = !unknown && explicitState(saved, true);
  if (!batch) return [review || local || (unknown ? 'unknown' : 'absent'), saved];
  if (review === 'absent') return [review];
  if (local === 'present' || (!review && local)) return [positiveState(local, saved), saved];
  const batchState = explicitState(checked, batch.full);
  if (batchState === 'present' || (!review && batchState)) return [positiveState(batchState, checked), checked];
  return [review ? 'review' : 'unknown'];
}

function toFacts(rows, source, options = {}) {
  const { rubric, batch } = options;
  return rows.map(([id, icon, name, yes, no, key]) => {
    const [state, evidence] = matchFact(source?.[key], batch?.facts?.[key], rubricState(rubric, id), options);
    const num = id === 'judge' && evidence?.numbers?.[0];
    const label = {
      present: evidence?.label || `${yes}${num ? ` (${num})` : ''}`,
      'ai-found': `${name}: AI-found, check the quote`,
      review: `${name}: from the review`,
      absent: no,
      unknown: unknownLabel(name, Boolean(batch)),
    }[state];
    return { id, icon, state, label, ...positiveDetails(evidence, state) };
  });
}

export const publishedFacts = (published, unknown) => toFacts(PUBLISHED, published, { unknown });
export const methodFacts = (checklist, unknown, rubric) => toFacts(METHOD, checklist, { unknown, rubric });

// Code fact → {state, dot, label, url}. Mirrors the collector's `status`
// (own_live / promised / own_unverified / unclear / none / unknown). `dot` is the
// tiny ✓/✗ on the GitHub mark: `ok` (live own code), `bad` (promised or none),
// null (unverified or unknown — no verdict to show). `unknown` means no full text
// was read, so absence is unproven.
export function codeView(code = {}) {
  const url = code.url || '';
  switch (code.status) {
    case 'own_live': return { state: 'present', dot: 'ok', label: 'Own code published and reachable', url };
    case 'promised': return { state: 'absent', dot: 'bad', label: 'Code promised, but the repository does not open', url };
    case 'own_unverified': return { state: 'present', dot: null, label: 'Own code exists; not verified that it works', url };
    case 'unclear': return { state: 'present', dot: null, label: 'A code link exists; whose it is is unclear', url };
    case 'unknown': return { state: 'unknown', dot: null, label: 'Code: unknown (full text not read)', url: '' };
    default: return { state: 'absent', dot: 'bad', label: 'No code', url: '' };
  }
}

const CODE_STATUSES = new Set(['own_live', 'own_unverified', 'unclear', 'promised', 'none']);

function batchCodeState(fact, view, full) {
  if (!fact) return 'unknown';
  if (Object.hasOwn(fact, 'present')) return explicitState(fact, full) || 'unknown';
  return CODE_STATUSES.has(fact.status) && (view.state === 'present' || full) ? view.state : 'unknown';
}

function evidenceCode(saved, checked, full) {
  const known = CODE_STATUSES.has(saved?.status);
  const fact = known ? saved : checked;
  const view = codeView(fact ?? { status: 'unknown' });
  const state = positiveState(known ? view.state : batchCodeState(fact, view, full), fact);
  if (state === 'unknown') return { ...view, state, dot: null, url: '', label: unknownLabel('Code', true) };
  const label = state === 'ai-found' ? 'Code: AI-found, check the quote'
    : fact.label || (state === view.state ? view.label : state === 'present' ? 'Code found' : 'No code found');
  return { state, label, dot: state === view.state ? view.dot : null, ...positiveDetails(fact, state),
    url: typeof fact?.url === 'string' && /^https?:\/\//i.test(fact.url) ? fact.url : '' };
}

export function todayFacts(saved, rubric, evidence) {
  const facts = evidence?.facts;
  const full = evidence?.coverage === 'full_text';
  const unknown = saved?.fulltext?.has_pdf === false;
  return {
    published: toFacts(PUBLISHED, saved?.published, { unknown, batch: { facts: facts?.published, full } }),
    method: toFacts(METHOD, saved?.method_checklist, { unknown, rubric, batch: { facts: facts?.method_checklist, full } }),
    code: evidenceCode(saved?.code, facts?.code, full),
  };
}

function checkedStatus(facts) {
  const ai = facts.filter(fact => fact.state === 'ai-found').length;
  const literal = facts.filter(fact => fact.state === 'present').length;
  const found = [ai ? `${ai} AI-found` : '', literal ? `${literal} literal` : ''].filter(Boolean).join(', ');
  return found ? `Checked · ${found}` : 'Checked';
}

export function evidenceStatus(row, { published, method, code }) {
  switch (row?.state) {
    case 'queued': return 'Queued';
    case 'running': return row.reason === 'fetching_full_text' ? 'Fetching full text' : 'Checking evidence';
    case 'done': return checkedStatus([...published, ...method, code]);
    case 'unavailable': {
      const readText = row.coverage === 'full_text' || row.coverage === 'partial_text';
      const status = readText ? 'Checked by rules only' : 'Full text unavailable';
      const reason = readText && row.reason === 'cloud source not verified public — rules only'
        ? 'cloud skipped: source not verified public'
        : readText ? row.reason?.replace(/ — rules only$/, '') : row.reason;
      return reason ? `${status} · ${reason}` : status;
    }
    default: return 'Not checked';
  }
}

// The TL;DR's last line: what was looked for and not found — the complement of the icon
// row, which shows only what WAS found. The card's own text scan misses things, so an absence
// is said only when the paper's review checklist (`rubric`: key → yes/no/na) answers "no" (the
// method icons already follow that answer). Without a review, or when no full text was read,
// there is no line.
const NOT_FOUND = { baselines: ['baselines', 'baselines'], ablation: ['ablation', 'ablation'],
  uncertainty: ['uncertainty', 'uncertainty'], external: ['external_validation', 'external validation'],
  repro: ['repro_detail', 'reproducibility'], code: ['code_data_released', 'code'] };
export function notFoundLine(method, code, rubric) {
  if (!rubric || [...method, code].some((fact) => fact.state === 'unknown')) return '';
  return [...method, { ...code, id: 'code' }]
    .filter((fact) => fact.state === 'absent' && NOT_FOUND[fact.id])
    .filter((fact) => String(rubric[NOT_FOUND[fact.id][0]] || '').toLowerCase() === 'no')
    .map((fact) => NOT_FOUND[fact.id][1]).join(' · ');
}

// Who is behind it: affiliations + max h-index + a presentation-only confidence
// (NOT the owner's “depends on” compute, which is out of scope). High when a
// known-org affiliation is present or the h-index is solid.
export function authorsView(authors = {}) {
  const affiliations = authors.affiliations || [];
  const hIndex = typeof authors.max_h_index === 'number' ? authors.max_h_index : null;
  const confident = affiliations.length > 0 || (hIndex != null && hIndex >= 20);
  return { affiliations, hIndex, confident, confidence: confident ? 'high' : 'low' };
}

// Why the AI TL;DR is not shown → one plain English line (no “card” jargon).
const AI_REASON_MESSAGE = {
  ai_disabled: 'AI is off in settings.',
  offline: 'Offline: AI TL;DR unavailable.',
  generation_failed: 'Could not make the AI TL;DR.',
  call_cap: 'Generation limit reached for this paper.',
  daily_token_cap: 'Daily token limit reached.',
  circuit_open: 'Generation paused for a while after errors.',
};

export const aiReasonMessage = (reason) => AI_REASON_MESSAGE[reason] || 'AI TL;DR is unavailable right now.';
