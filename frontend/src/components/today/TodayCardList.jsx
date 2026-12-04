import PaperCard from './PaperCard.jsx';

export default function TodayCardList({ visible, view, listRef, decideCard, llmEnabled, evidence, reviewFailures, onShowAll, label = 'Today’s shortlist' }) {
  if (!visible.length) return <p className="text-xs text-slate-500 p-3">This source filter hides the shortlist.{' '}
    <button type="button" onClick={onShowAll} className="min-h-11 text-forest-800 underline">Show all sources</button>
  </p>;
  return <ul ref={listRef} tabIndex={-1} role="list" aria-label={label} className="list-none space-y-3 outline-none">
    {visible.map(member => <li key={member.paper.item_id}>
      <PaperCard paper={member.paper}
        selectionPolicy={member.selectionPolicy} selected={view.selectedIds.has(member.paper.item_id) && member.display.selectable}
        onToggleSelect={member.browse ? undefined : view.toggleSelect} llmEnabled={llmEnabled} visitId={view.visit.id}
        exposureId={member.selectionId ?? view.visit.id} memberState={member.browse ? undefined : member.display} currentFacts={member.facts} statusFresh={view.fresh}
        busy={view.busy || !view.fresh} onRetry={() => view.retry(member)}
        cardPreview={member.cardPreview ?? view.visit.cardPreview} poolTotal={member.poolTotal ?? view.visit.funnel?.pool_total}
        evidence={evidence?.[member.paper.stable_feed_key]} reviewFailure={reviewFailures?.[member.paper.stable_feed_key]}
        onDecide={(_id, priority) => decideCard(member.paper, priority)} decisionPending={view.decisionPending} />
    </li>)}
  </ul>;
}
