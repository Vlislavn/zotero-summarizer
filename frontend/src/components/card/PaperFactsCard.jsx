// Shared card: AI TL;DR → evidence → who-is-behind. Today's panel always renders;
// pending cards use the batch snapshot, without a per-paper read.

import useCard from './useCard.js';
import AiSummary from './AiSummary.jsx';
import { EvidencePanel, FactLegend, FactStrip, WhoLine } from './FactStrip.jsx';
import Icon from '../ui/Icon.jsx';
import { authorsView, codeView, evidenceStatus, methodFacts, notFoundLine, publishedFacts, todayFacts } from './cardModel.js';

function paperFacts(facts = {}, rubric) {
  const noFullText = facts.fulltext?.has_pdf === false;
  return {
    published: publishedFacts(facts.published, noFullText),
    method: methodFacts(facts.method_checklist, noFullText, rubric),
    code: codeView(facts.code || (noFullText ? { status: 'unknown' } : undefined)),
  };
}

function CardMore({ facts }) {
  return <details className="group">
    <summary className="flex min-h-8 cursor-pointer list-none items-center gap-1 rounded text-[12px] text-slate-600 hover:text-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-forest-600 [&::-webkit-details-marker]:hidden">
      <Icon name="chevron" size={14} className="transition-transform duration-150 group-open:rotate-90" />more
    </summary>
    <div className="mt-2"><FactLegend {...facts} /></div>
  </details>;
}

// The paper page sets reading-size type on every p/li in its main column; the card
// keeps its compact scale there (unboxed: the verdict card above is the only box).
const PAPER_SCALE = '[&_li]:!text-[13px] [&_li]:!leading-snug [&_p]:!text-[12px] [&_p]:!leading-snug';

// `rubric` = the paper's review checklist, when the caller has a review: it decides the method
// icons (yes/no) and gates the “Not found” line.
export default function PaperFactsCard({ cardKey, variant = 'today', rubric = null, preview, evidence }) {
  if (!cardKey) {
    if (variant !== 'today') return null;
    const facts = todayFacts(null, rubric, evidence);
    return <div className="mt-3"><EvidencePanel {...facts} status={evidenceStatus(evidence, facts)} /></div>;
  }
  return <QueriedFactsCard {...{ cardKey, variant, rubric, preview, evidence }} />;
}

function QueriedFactsCard({ cardKey, variant, rubric, preview, evidence }) {
  const cardQuery = useCard(cardKey, !preview);
  const card = cardQuery.data || preview;
  const paper = variant === 'paper';
  const facts = paper ? paperFacts(card?.facts, rubric) : todayFacts(preview ? null : card?.facts, rubric, evidence);
  const skeleton = cardQuery.isLoading && <div className="mt-2 h-4 w-2/3 animate-pulse rounded bg-slate-100" aria-hidden="true" />;
  if (paper && (cardQuery.error || !card)) return skeleton || null;
  return (
    <div className={paper ? `space-y-2.5 ${PAPER_SCALE}` : 'mt-3 space-y-2.5'}>
      {card ? <AiSummary cardKey={cardKey} card={card}
        notFound={paper ? notFoundLine(facts.method, facts.code, rubric) : ''} /> : skeleton}
      {paper ? <FactStrip {...facts} /> : <EvidencePanel {...facts} status={evidenceStatus(evidence, facts)} />}
      <WhoLine authors={authorsView(card?.facts?.authors)} />
      {paper && <CardMore facts={facts} />}
    </div>
  );
}
