// Pure derivations for the Today slate: who is visible, selectable and ticked.
import { VISIT_LIMIT } from '../../utils/todayVisit.js';

// A fresh selection already includes status. Use it until the next status read;
// do not revive its queue after a failed or offline poll.
export function reviewPreparation(visit, query) {
  if (query.isError || query.fetchStatus === 'paused') return null;
  if (visit?.preparation?.review_activity && Date.parse(visit.createdAt) > query.dataUpdatedAt) {
    return visit.preparation;
  }
  return query.data?.preparation;
}

export function browseMembers(visit, older = false) {
  const snapshot = older ? visit?.archive : visit;
  const rows = older ? snapshot?.rows ?? [] : [...(visit?.overflow ?? []), ...(visit?.unreviewed ?? [])];
  const retained = visit?.members ?? [];
  const ids = new Set(retained.map(member => member.paper.item_id));
  const keys = new Set(retained.map(member => member.paper.stable_feed_key).filter(Boolean));
  const decided = new Set(visit?.browseDecided);
  const limit = snapshot?.revealed ?? VISIT_LIMIT;
  if (older) for (const paper of [...(visit?.overflow ?? []), ...(visit?.unreviewed ?? [])]) {
    ids.add(paper.item_id);
    if (paper.stable_feed_key) keys.add(paper.stable_feed_key);
  }
  const available = rows.filter(p => !ids.has(p.item_id) && !keys.has(p.stable_feed_key));
  return { more: Math.max(0, available.length - limit), cards: available.slice(0, limit)
    .filter(paper => !decided.has(paper.item_id)).map(paper => ({
      paper: !older && !paper.role ? { ...paper, role: 'unreviewed' } : paper, browse: true,
      selectionPolicy: visit?.selectionPolicy, selectionId: snapshot?.id,
      cardPreview: snapshot?.cardPreview, poolTotal: snapshot?.funnel?.pool_total, display: { selectable: false } })) };
}

export function shortlistIds(visit) {
  return new Set([
    ...(visit?.members ?? []).map(member => member.paper.item_id),
    ...browseMembers(visit).cards.map(member => member.paper.item_id),
  ]);
}

export function pickMembers(members, feedFilter, selectedIds) {
  const visible = members.filter(member => !feedFilter || member.paper.feed_name === feedFilter);
  const selectable = visible.filter(member => member.display.selectable);
  const selected = selectable.filter(member => selectedIds.has(member.paper.item_id));
  const selectedReady = selected.filter(member => member.display.reviewReady);
  const allSelected = selectable.length > 0 && selectable.every(member => selectedIds.has(member.paper.item_id));
  return { visible, selectable, selected, selectedReady, allSelected };
}

export function sortedFeedNames(members) {
  return [...new Set(members.map(member => member.paper.feed_name).filter(Boolean))].sort();
}
