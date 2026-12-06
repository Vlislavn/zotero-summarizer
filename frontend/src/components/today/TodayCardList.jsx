import { useQuery } from '@tanstack/react-query';
import { fetchDailyMembers } from '../../api/dailyApi.js';
import { TODAY_MEMBERS_QUERY } from '../../utils/todayVisit.js';
import PaperCard from './PaperCard.jsx';

function useBrowseFacts(visible, visitId) {
  const ids = visible.filter(({ browse, paper }) => browse && paper.role === 'unreviewed').map(({ paper }) => paper.item_id);
  return useQuery({
    queryKey: [...TODAY_MEMBERS_QUERY, 'browse', visitId, ids], enabled: Boolean(ids.length),
    queryFn: async ({ signal }) => {
      const members = [];
      for (let i = 0; i < ids.length; i += 20) {
        const page = await fetchDailyMembers(ids.slice(i, i + 20), signal);
        members.push(...page.members);
      }
      return { members };
    },
    select: data => Object.fromEntries(data.members.map(row => [row.item_id, row])),
    refetchOnWindowFocus: false,
  }).data;
}

export default function TodayCardList({ visible, view, listRef, decideCard, llmEnabled, evidence, reviewFailures, preparation, onShowAll, label = 'Today’s shortlist' }) {
  const browseFacts = useBrowseFacts(visible, view.visit?.id);
  if (!visible.length) return <p className="text-xs text-slate-500 p-3">This source filter hides the shortlist.{' '}
    <button type="button" onClick={onShowAll} className="min-h-11 text-forest-800 underline">Show all sources</button>
  </p>;
  return <ul ref={listRef} tabIndex={-1} role="list" aria-label={label} className="list-none space-y-3 outline-none">
    {visible.map(member => <li key={member.paper.item_id}>
      <PaperCard paper={member.paper}
        selectionPolicy={member.selectionPolicy} selected={view.selectedIds.has(member.paper.item_id) && member.display.selectable}
        onToggleSelect={member.browse ? undefined : view.toggleSelect} llmEnabled={llmEnabled} visitId={view.visit.id}
        exposureId={member.selectionId ?? view.visit.id} memberState={member.browse ? undefined : member.display}
        currentFacts={member.browse ? browseFacts?.[member.paper.item_id] : member.facts} statusFresh={view.fresh}
        busy={view.busy || !view.fresh} onRetry={() => view.retry(member)}
        cardPreview={member.cardPreview ?? view.visit.cardPreview} poolTotal={member.poolTotal ?? view.visit.funnel?.pool_total}
        evidence={evidence?.[member.paper.stable_feed_key]} preparation={preparation}
        reviewFailure={reviewFailures?.[member.paper.stable_feed_key]}
        onDecide={(_id, priority) => decideCard(member.paper, priority)} decisionPending={view.decisionPending} />
    </li>)}
  </ul>;
}
