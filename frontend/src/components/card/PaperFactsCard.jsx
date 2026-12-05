// The analyzed card uses the existing no-model card GET. Pending previews use
// the shared batch snapshot until a usable review exists; no per-paper fetch.
import useCard from './useCard.js';
import AiSummary from './AiSummary.jsx';
import { EvidencePanel, WhoLine } from './FactStrip.jsx';
import { authorsView, evidenceView } from './cardModel.js';

// The reading page uses larger type for prose. Keep the evidence band compact.
const PAPER_SCALE = '[&_li]:!text-[13px] [&_li]:!leading-snug [&_p]:!text-[12px] [&_p]:!leading-snug';

export default function PaperFactsCard({ cardKey, variant = 'today', quality, preview, evidence }) {
  const paper = variant === 'paper';
  if (!cardKey) return paper ? null
    : <div className="mt-3"><EvidencePanel {...evidenceView(null, quality, evidence)} /></div>;
  return <QueriedFactsCard {...{ cardKey, paper, quality, preview, evidence }} />;
}

function QueriedFactsCard({ cardKey, paper, quality, preview, evidence }) {
  const cardQuery = useCard(cardKey, !preview);
  const card = cardQuery.data || preview;
  const facts = evidenceView(preview ? null : card?.facts, quality, evidence);
  return (
    <div className={paper ? `space-y-2.5 ${PAPER_SCALE}` : 'mt-3 space-y-2.5'}>
      {cardKey && card && (!preview || card.ai?.bullets?.length > 0) && <AiSummary cardKey={cardKey} card={card} />}
      <EvidencePanel {...facts} />
      <WhoLine authors={authorsView(card?.facts?.authors)} />
    </div>
  );
}
