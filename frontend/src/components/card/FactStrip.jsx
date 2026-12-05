import Icon from '../ui/Icon.jsx';
import { factReason, factUrl, frontValue, provenance } from './cardModel.js';

const EYEBROW = 'text-[11px] font-medium uppercase tracking-[0.06em] text-slate-600';

function FrontFact({ fact }) {
  return <div className="min-w-0 break-words">
    <dt className="inline font-medium text-slate-700">{fact.label}: </dt>
    <dd className="inline">{frontValue(fact)}{fact.conflict && <span className="text-amber-800"> · Review disagrees</span>}</dd>
  </div>;
}

function FrontGroup({ title, facts, single = false }) {
  return <div className="grid grid-cols-[5rem_minmax(0,1fr)] items-baseline gap-1.5">
    <p className={`${EYEBROW} whitespace-nowrap`}>{title}</p>
    <dl className={`grid min-w-0 gap-x-2 gap-y-0.5 ${single ? '' : 'grid-cols-2'}`}>
      {facts.map(fact => <FrontFact key={fact.slot} fact={fact} />)}
    </dl>
  </div>;
}

function EvidenceDetail({ fact }) {
  const location = [fact.page && `Page ${fact.page}`, fact.section].filter(Boolean).join(' · ');
  const url = ['repo', 'platform', 'data'].includes(fact.slot) && factUrl(fact);
  return <li className="border-t border-slate-200 py-2 first:border-t-0">
    <p><span className="font-medium text-slate-900">{fact.label}: {frontValue(fact)}</span>
      {' · '}{provenance(fact) || factReason(fact)}
    </p>
    {fact.asked && <p>Asked: {fact.asked}</p>}
    {fact.quote && <>
      <p className="text-slate-500">{location || 'Location not recorded'}</p>
      <blockquote className="mt-0.5 border-l border-slate-300 pl-2">“{fact.quote}”</blockquote>
    </>}
    {fact.conflict && <p className="mt-1 text-amber-800">Review disagrees: it marked this item “no”.{fact.reviewQuote && <> “{fact.reviewQuote}”</>}</p>}
    {fact.repoCandidate && <p>{fact.repoCandidate.status === 'promised' ? 'Repo link unreachable' : 'Repo link found; ownership not established'}: {fact.repoCandidate.url}</p>}
    {url && <a className="inline-flex min-h-11 items-center text-forest-800 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-forest-700"
      href={url} target="_blank" rel="noreferrer noopener">Open {fact.label.toLowerCase()} ↗</a>}
  </li>;
}

// Fixed front positions, one native disclosure, no per-fact actions.
export function EvidencePanel({ published, method, code, status }) {
  const methodLead = method.find(fact => fact.status === 'found');
  return <section aria-label="Paper evidence" className="space-y-1.5 rounded-lg border border-slate-200 px-2.5 py-2 text-xs text-slate-700">
    <FrontGroup title="Published" facts={published.slice(0, 2)} />
    <FrontGroup title="Method" facts={[methodLead || { slot: 'method', label: 'Study details' }]} single />
    <FrontGroup title="Code" facts={code} />
    <p className="border-t border-slate-200 pt-1.5 text-slate-600">{status}</p>
    <details className="group">
      <summary className="flex min-h-11 cursor-pointer list-none items-center gap-1 rounded text-forest-800 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-forest-700 [&::-webkit-details-marker]:hidden">
        <Icon name="chevron" size={14} className="transition-transform duration-150 group-open:rotate-90" />View evidence
      </summary>
      <ul className="break-words leading-relaxed">
        {[...published, ...method, ...code].map(fact => <EvidenceDetail key={fact.slot} fact={fact} />)}
      </ul>
    </details>
  </section>;
}

// Who is behind the paper: one quiet line, independent of evidence.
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
