// Compact facts for the paper page; Today shows every icon with the source status
// and lets touch and keyboard users open the same details.

import { useId, useState } from 'react';
import Icon from '../ui/Icon.jsx';

const SHELL = {
  present: 'rounded-full bg-sage-100 text-forest-800',
  'ai-found': 'rounded-full border-2 border-amber-500 bg-amber-50 text-amber-800',
  review: 'rounded-sm border border-mist-400 bg-mist-50 text-mist-800',
  absent: 'rounded-full text-slate-500 opacity-45',
  unknown: 'rounded-full border border-dashed border-slate-300 text-slate-500 opacity-70',
};
const DOT = { ok: ['bg-forest-800', 'check'], bad: ['bg-rose-500', 'x'] };

function FactIcon({ icon, state, label, dot = null, compact = false, decorative = false }) {
  const box = compact ? 'h-6 w-6' : 'h-8 w-8 sm:h-7 sm:w-7';
  return (
    <span role={decorative ? undefined : 'img'} aria-label={decorative ? undefined : label}
      aria-hidden={decorative || undefined} title={decorative ? undefined : label}
      className={`relative inline-flex shrink-0 items-center justify-center ${box} ${SHELL[state]}`}>
      <Icon name={icon} size={compact ? 14 : 16} />
      {state === 'ai-found' && <span aria-hidden="true"
        className="absolute -bottom-1 -right-1 rounded-full bg-amber-100 px-0.5 text-[9px] font-medium leading-3 text-amber-900">AI</span>}
      {dot && <span aria-hidden="true"
        className={`absolute -bottom-0.5 -right-0.5 flex h-4 w-4 items-center justify-center rounded-full border-[1.5px] border-white text-white ${DOT[dot][0]}`}>
        <Icon name={DOT[dot][1]} size={8} strokeWidth={3.5} />
      </span>}
    </span>
  );
}

function CodeIcon({ code, compact }) {
  const icon = <FactIcon icon="github" state={code.state} label={code.label} dot={code.dot} compact={compact} />;
  return code.url
    ? <a href={code.url} target="_blank" rel="noreferrer noopener" className="-m-1.5 inline-flex p-1.5 hover:opacity-80">{icon}</a>
    : icon;
}

const isFound = (fact) => fact.state === 'present';

// Found facts only (published, method, then the code mark), one compact row.
export function FactStrip({ published, method, code }) {
  const found = [...published, ...method].filter(isFound);
  if (!found.length && !isFound(code)) {
    // Silence would read as “checked, nothing there”, so say which of the two it is.
    const unread = [...published, ...method, code].some((f) => f.state === 'unknown');
    return (
      <p className="text-[12px] text-slate-500">
        Code, data, method: {unread ? 'full text not read' : 'nothing found'}
      </p>
    );
  }
  return (
    <div role="group" aria-label="What the paper has" className="flex flex-wrap items-center gap-1">
      {found.map((f) => <FactIcon key={f.id} {...f} />)}
      {isFound(code) && <CodeIcon code={code} />}
    </div>
  );
}

const LEGEND_LABEL = 'text-[11px] font-medium uppercase tracking-[0.06em] text-slate-500';

function StateKey({ today = false, hasReview = false }) {
  return <p className="text-[11px] leading-snug text-slate-600">
    {today ? <>Green: literal match in the paper (e.g. repository link) · Amber: found by AI from the paper, about 50% reliable: tap to read the quote and check · faint: not found · dashed: unknown (full text not read / not checked){hasReview && ' · square: from the review'}</>
      : 'Green circle: present · faint icon: not found · dashed: unknown (full text not read)'}.
  </p>;
}

function EvidenceGroup({ title, facts, opened, onOpen, detailId }) {
  return <div role="group" aria-label={title}>
    <p className={LEGEND_LABEL}>{title}</p>
    <div className="flex flex-wrap">
      {facts.map(fact => <button key={fact.id} type="button" aria-label={fact.label} title={fact.label}
        aria-expanded={opened === fact.id} aria-controls={detailId} onClick={() => onOpen(fact.id)}
        className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-forest-600 aria-expanded:bg-slate-100">
        <FactIcon {...fact} decorative />
      </button>)}
    </div>
  </div>;
}

const SOURCE_LABELS = { rule: 'Paper text', jev: 'Paper text', pdf_annotation: 'PDF link' };

function sourceLabel(fact) {
  return [fact.page ? `Page ${fact.page}` : fact.section, SOURCE_LABELS[fact.source] ?? fact.source].filter(Boolean).join(' · ');
}

// One disclosure per Today card, opened by any icon (also on touch/keyboards).
export function EvidencePanel({ published, method, code, status }) {
  const [opened, setOpened] = useState(null);
  const detailId = useId();
  const codeFact = { ...code, id: 'code', icon: 'github' };
  const facts = [...published, ...method, codeFact];
  const detail = facts.find(fact => fact.id === opened);
  const location = detail && sourceLabel(detail);
  const toggle = id => setOpened(current => current === id ? null : id);
  return <section aria-label="Paper evidence" className="space-y-1.5 rounded-lg border border-slate-200 px-2.5 py-2">
    <p className="text-xs font-medium text-slate-700">{status}</p>
    <div className="flex flex-wrap gap-x-3 gap-y-1">
      <EvidenceGroup title="Published" facts={published} opened={opened} onOpen={toggle} detailId={detailId} />
      <div className="flex flex-wrap gap-x-2">
        <EvidenceGroup title="Method" facts={method} opened={opened} onOpen={toggle} detailId={detailId} />
        <EvidenceGroup title="Code" facts={[codeFact]} opened={opened} onOpen={toggle} detailId={detailId} />
      </div>
    </div>
    <StateKey today hasReview={facts.some(fact => fact.state === 'review')} />
    <div id={detailId} hidden={!detail} className="break-words rounded bg-slate-50 px-2 py-1.5 text-xs leading-relaxed text-slate-700">
      {detail && <>
        <p className="font-medium">{detail.label}</p>
        {detail.asked && <p className="mt-0.5">Asked: {detail.asked}</p>}
        {detail.quote && <blockquote className="mt-0.5">“{detail.quote}”</blockquote>}
        {location && <p className="mt-0.5">Source: {location}</p>}
        {detail.url && <a className="inline-flex min-h-11 items-center text-forest-800 underline" href={detail.url}
          target="_blank" rel="noreferrer noopener">Open code repository ↗</a>}
      </>}
    </div>
  </section>;
}

// Legend for “more” on the paper page: the same icons with their words, grouped.
export function FactLegend({ published, method, code }) {
  const group = (title, facts) => (
    <div>
      <p className={LEGEND_LABEL}>{title}</p>
      <ul className="mt-1 space-y-1">
        {facts.map((f) => (
          <li key={f.id} className="flex items-center gap-2 text-[12px] leading-snug text-slate-600">
            <FactIcon {...f} compact />{f.label}
          </li>
        ))}
      </ul>
    </div>
  );
  return (
    <div className="space-y-2.5">
      <div className="grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
        {group('Published', published)}
        {group('Method', method)}
      </div>
      <div>
        <p className={LEGEND_LABEL}>Code</p>
        <p className="mt-1 flex items-center gap-2 text-[12px] leading-snug text-slate-600">
          <CodeIcon code={code} compact />{code.label}
        </p>
      </div>
      <StateKey />
    </div>
  );
}

// Who is behind the paper: ONE quiet line; confidence is a dot, not a sentence.
export function WhoLine({ authors }) {
  const parts = [...authors.affiliations, authors.hIndex != null ? `h-index ${authors.hIndex}` : null].filter(Boolean);
  if (!parts.length) return null;
  const confidence = `Confidence: ${authors.confidence}`;
  return (
    <p className="flex min-w-0 items-center gap-1.5 text-[12px] text-slate-500" title={`Who is behind it: ${parts.join(' · ')}`}>
      <Icon name="building" size={14} className="text-slate-400" />
      <span className="truncate">{parts.join(' · ')}</span>
      <span role="img" aria-label={confidence} title={confidence}
        className={`h-1.5 w-1.5 shrink-0 rounded-full ${authors.confident ? 'bg-forest-600' : 'border border-slate-400'}`} />
    </p>
  );
}
