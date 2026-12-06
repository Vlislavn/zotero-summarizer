import { feedLabel } from '../../utils/feedText.js';
import { Disclosure } from '../paper/review/primitives.jsx';
import { ReadCoverage, rigorDisplay } from '../paper/review/ReviewCoverage.jsx';
import { CHIP_TONE, gradeTone, letterMuted, mutedReason, qualityBasis } from '../paper/review/tones.js';

const ANALYZED = 'analyzed-today-v1';
const POLICY = {
  control: 'Relevance-led (control)', quality_first: 'Quality-first',
  [ANALYZED]: 'Analyzed (usable full-text review required)',
};
const RANK_BASIS = {
  relevance_goal_citation: 'Relevance, goals and known citations',
  quality_first: 'Quality-led cohort key',
  goal_cos: 'Similarity to your goal text',
  goal_lib: 'Similarity to your goals and saved papers',
};
const PICKER_BASIS = {
  model_adjusted: 'Model-role key with the recorded quality adjustment',
  cohort: 'Cohort key', surprise: 'Surprise key',
};
const ROLE_REASON = {
  model: 'Main recommendation from the eligible pool.',
  surprise: 'Exploration: an unexpected pick, not a stronger quality endorsement.',
  diversity: 'Exploration: outside your usual saved-paper mix, not a stronger quality endorsement.',
};

// Plain one-line answer to "why is this here?" (English, lower-case clauses). Honest
// details live behind “more” in the disclosure below.
const WHY_WORD = {
  'Strong goal match': 'very close to your goals', 'On-topic for you': 'on topic for your goals',
  "Like papers you've saved": 'like papers you saved', 'Off your usual track': 'off your usual track',
  'High model relevance': 'high model score', 'Highly cited': 'highly cited', Surprising: 'surprising',
};
const ROLE_LINE = {
  surprise: 'Surprise pick', diversity: 'Outside your usual mix', model: 'Top recommendation',
};
const GOAL_WHY = new Set(['Strong goal match', 'On-topic for you']);

function whyWord(reason) {
  const senior = /^Senior authors \(h=(\d+)\)$/.exec(reason);
  return senior ? `senior authors (h-index ${senior[1]})` : WHY_WORD[reason];
}

function selectionLine(paper, selectionPolicy, blinded, poolTotal) {
  if (blinded) return 'Reasons hidden to keep the selection blind.';
  // goals.yaml entries may carry stray quotes/commas; display-trim only.
  const goal = paper.selection_evidence?.rank?.goal?.replace(/^[\s"'“”«»]+|[\s"'“”«»,;]+$/g, '');
  if (selectionPolicy === ANALYZED) {
    const age = paper.age_days === 0 ? 'today' : paper.age_days === 1 ? '1 day ago'
      : Number.isInteger(paper.age_days) ? `${paper.age_days} days ago` : null;
    const match = paper.why?.find(reason => GOAL_WHY.has(reason));
    const matchText = goal && Number.isFinite(paper.goal_sim)
      ? `${match === 'Strong goal match' ? 'Strong goal match' : 'Closest goal'}: “${goal}”` : null;
    return [paper.pool_position && poolTotal && `#${paper.pool_position} of ${poolTotal}`, matchText,
      paper.feed_name && feedLabel(paper.feed_name), age].filter(Boolean).join(' · ')
      || (paper.role === 'unreviewed' ? 'Waiting for analysis' : 'Selected from your reviewed papers');
  }
  const selection = paper.selection_evidence?.selection;
  if (!PICKER_BASIS[selection?.basis]) return 'Selection reasons not recorded';
  const goalLed = paper.selection_evidence?.rank?.basis === 'goal_cos'
    && !['surprise', 'diversity'].includes(selection.requested_role);
  const goalHead = goal ? `Close to your goal “${goal}”` : 'Close to your goals';
  const head = goalLed ? goalHead : ROLE_LINE[selection.requested_role] || 'Picked for you';
  const tail = (Array.isArray(paper.why) ? paper.why : [])
    .filter((reason) => !(goalLed && GOAL_WHY.has(reason))).map(whyWord).filter(Boolean).slice(0, 2);
  return [head, ...tail].join(' · ');
}

function reviewPresentation(paper) {
  const review = paper.selection_evidence?.review;
  const { grade, text: basis } = rigorDisplay(paper.quality?.grade, paper.quality);
  const band = paper.quality?.quality_band || '';
  if (review?.join === 'matched') {
    if (review.needs_pdf === true) return {
      text: 'Review: full text unavailable', tone: 'amber',
      detail: 'The current entry needs readable full text. Access failure is not a scientific-quality judgment.',
    };
    if (review.digest_usable === true) {
      const current = review.quality_origin === 'current_entry';
      const greyA = current && letterMuted(grade, band) ? `Grey A: checklist only — ${mutedReason(band)}.` : '';
      const flag = grade && current && paper.recommendation?.quality_flag;
      const markedD = flag?.grade === 'D';
      const rigor = flag ? `Quality flag: ${grade}` : `Rigor ${grade}`;
      return {
        text: current ? (grade ? `${rigor}${markedD ? ' · marked, not hidden' : ''}` : basis) : null,
        basis: grade && current ? [basis, qualityBasis(paper.quality)].filter(Boolean).join(' · ') : null,
        markedD,
        tone: flag ? 'amber' : current ? gradeTone(grade, band) : 'slate', title: greyA,
        detail: [markedD && 'Today marks this D instead of hiding the paper for its grade.',
          'The review’s assessment is not independent scientific validation.', greyA,
          'Items the review could not assess do not count as misses. They may be out of scope or not read.'
        ].filter(Boolean).join(' '),
      };
    }
    if (review.digest_usable === false) return {
      text: 'Review: not ready', tone: 'slate',
      detail: 'A current entry matched, but its digest is not usable. Failure and staleness are not recorded here.',
    };
  }
  if (review?.quality_origin === 'legacy_row' && basis) return {
    text: grade ? `Legacy rigor ${grade} · current review unconfirmed` : basis,
    basis: grade ? basis : null, tone: 'slate',
    detail: 'This grade comes from the saved triage row. A current join miss does not establish whether a review is absent, stale or failed.',
  };
  if (paper.review_ready === true && review?.join !== 'unavailable') return {
    text: null, tone: 'slate',
    detail: 'This older payload reports an available review but does not record its quality origin.',
  };
  return {
    text: null, tone: 'slate',
    detail: 'No usable current review is established here. A join miss does not establish whether a review is absent, stale or failed; missing evidence is not a neutral or negative grade.',
  };
}

function roleReason(paper, selectionPolicy) {
  if (selectionPolicy === ANALYZED) {
    const usesLibrary = paper.selection_evidence?.rank?.basis === 'goal_lib';
    if (paper.role === 'unreviewed') return usesLibrary
      ? 'After papers with a review, ordered by similarity to your goals and saved papers.'
      : 'After papers with a review, ordered by goal similarity when recorded.';
    if (paper.role === 'exploration') return 'Random check from just below the bar; flagged quality.';
    return usesLibrary
      ? 'Has a usable full-text review. Ordered by reading priority, then similarity to your goals and saved papers.'
      : 'Has a usable full-text review. Ordered by reading priority, then goal similarity.';
  }
  const selection = paper.selection_evidence?.selection;
  if (!PICKER_BASIS[selection?.basis]) return 'Selection details were not recorded for this card.';
  const requested = selection.requested_role;
  if (paper.role === 'model_fallback' && ['surprise', 'diversity'].includes(requested)) {
    return `Main recommendation filling an unfilled ${requested} slot.`;
  }
  return ROLE_REASON[requested] || 'Selection role was not recorded.';
}

function observedNumber(value) {
  return Number.isFinite(value) ? String(value) : 'Unknown';
}

function Observations({ paper, selectionPolicy }) {
  const evidence = paper.selection_evidence;
  if (!evidence || evidence.basis === 'not_observed') return null;
  const selection = evidence.selection;
  const stored = evidence.stored;
  const priority = ['must_read', 'should_read', 'could_read', 'dont_read'].includes(stored?.reading_priority)
    ? stored.reading_priority : 'Unknown';
  const score = stored?.composite_recorded === false ? 'Composite not recorded'
    : Number.isFinite(paper.composite_score) ? `${paper.composite_score.toFixed(2)}/5` : 'Unknown';
  const rows = [
    ['Policy at selection', POLICY[selectionPolicy] || 'Not recorded'],
    ['Displayed composite', score],
    ['Stored priority (separate)', priority],
    ['Cohort ranking', RANK_BASIS[evidence.rank?.basis] || 'Not recorded'],
    ['Cohort key', observedNumber(evidence.rank?.key)],
    ['Picker', PICKER_BASIS[selection?.basis] || 'Not recorded'],
    ['Picker key', observedNumber(selection?.key)],
    ['Quality adjustment', selection?.bonus_policy === 'not_used' ? 'Not used'
      : observedNumber(selection?.quality_bonus)],
  ];
  return <>
    <dl className="mt-2 space-y-1">
      {rows.map(([label, value]) => <div key={label} className="flex flex-wrap gap-x-2">
        <dt className="text-slate-600">{label}:</dt><dd className="break-words">{value}</dd>
      </div>)}
    </dl>
    {selection?.band_restricted === true && <p className="mt-2">
      The quality adjustment reorders only within the existing relevance-category slots.
    </p>}
    <p className="mt-2">These are selection observations, not raw model predictions or calibrated probabilities.
      {' '}Stored priority is separate from the displayed composite band.
      {selectionPolicy !== ANALYZED && ' Cards keep the server’s role-grouped order, not composite-score order.'}</p>
  </>;
}

function evidenceView({ paper, selectionPolicy, currentStatus, retained = false }) {
  const evidence = paper.selection_evidence;
  const blinded = selectionPolicy === 'interleave' || evidence?.mode === 'interleave'
    || evidence?.basis === 'unavailable_blinded';
  const observed = retained ? { ...paper, quality: currentStatus?.quality, review_ready: currentStatus?.review_ready,
    recommendation: currentStatus?.recommendation,
    selection_evidence: { review: currentStatus?.review_evidence } } : paper;
  const assessed = observed.selection_evidence?.review?.digest_usable === true;
  const review = blinded ? { text: 'Review evidence: unavailable (blinded selection)', tone: 'slate' }
    : paper.role === 'unreviewed' && !assessed ? { text: 'Rigor: not assessed', tone: 'slate' }
    : retained && !currentStatus?.available
      ? { text: 'Updating review status…', tone: 'slate', detail: 'Use Refresh status (under More) if this stays. The reasons below were recorded when the shortlist was made.' }
      : reviewPresentation(observed);
  return { blinded, review };
}

function openReason(event, id) {
  const details = document.getElementById(id);
  if (!details) return;
  event.preventDefault();
  details.open = true;
  details.querySelector('summary')?.focus();
}

export function TodayReadCoverage({ paper, currentStatus, retained, selectionPolicy }) {
  const review = retained ? currentStatus?.review_evidence : paper.selection_evidence?.review;
  if (selectionPolicy === 'interleave' || paper.selection_evidence?.mode === 'interleave'
      || review?.digest_usable !== true) return null;
  return <ReadCoverage window={review.text_window} basis={review.digest_basis}
    quality={retained ? currentStatus?.quality : paper.quality} />;
}

// The ONE plain line answering "why is this here?": [grade chip] [caveat ·] [reason].
export function SelectionWhy({ note = null, ...props }) {
  const { paper, selectionPolicy } = props;
  const { blinded, review } = evidenceView(props);
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1">
      {review.text && <RigorChip review={review} detailsId={props.detailsId} />}
      {review.basis && <span className="text-[12px] text-slate-700">{review.basis}</span>}
      <p className="text-xs text-slate-700">
        {note && <span className={note.warn ? 'text-amber-800' : 'text-slate-500'}>{note.text} </span>}
        {selectionLine(paper, selectionPolicy, blinded, props.poolTotal)}
      </p>
    </div>
  );
}

function RigorChip({ review, detailsId }) {
  const chip = `inline-flex max-w-full items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${CHIP_TONE[review.tone] || CHIP_TONE.slate}`;
  return review.markedD && detailsId
    ? <a href={`#${detailsId}`} onClick={event => openReason(event, detailsId)}
      className={`${chip} min-h-11 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-forest-700`}>{review.text}</a>
    : <span title={review.title || undefined} className={chip}>{review.text}</span>;
}

// The existing selection disclosure: authors and abstract above the why details.
export function SelectionDetails({ children, ...props }) {
  const { paper, selectionPolicy } = props;
  const { blinded, review } = evidenceView(props);
  return <div className="[&_summary]:text-slate-600">
    <Disclosure id={props.detailsId} summary="more">
      <div className="text-xs text-slate-600 leading-relaxed break-words">
        {children}
        {blinded ? <p>Review and selection details are withheld to keep this selection blinded.</p> : <>
          {props.retained && <p>Reasons recorded when this paper was selected; not a new ranking.</p>}
          <p>{roleReason(paper, selectionPolicy)}</p>
          {selectionPolicy !== ANALYZED && Array.isArray(paper.why) && paper.why.length > 0 && <ul className="mt-1 list-disc pl-4">
            {paper.why.map((reason) => <li key={reason}>{reason}</li>)}
          </ul>}
          <p className="mt-2">{review.detail}</p>
          {selectionPolicy !== ANALYZED && <Observations paper={paper} selectionPolicy={selectionPolicy} />}
        </>}
      </div>
    </Disclosure>
  </div>;
}
