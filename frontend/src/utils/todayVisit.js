import { readStorage, writeStorage } from './safeStorage.js';
import { formatDuration } from './stepModelStatus.js';

export const TODAY_VISIT_QUERY = ['today-visit'];
export const TODAY_MEMBERS_QUERY = ['today-members'];
export const TODAY_STORAGE_KEY = 'zs.todayVisit.v1';
export const VISIT_LIMIT = 15;

function validPaper(paper) {
  return paper && Number.isSafeInteger(paper.item_id) && paper.item_id > 0
    && ((typeof paper.item_key === 'string' && paper.item_key.length > 0)
      || (paper.role === 'unreviewed' && typeof paper.stable_feed_key === 'string' && paper.stable_feed_key.length > 0));
}

export function readTodayVisit() {
  const raw = readStorage(TODAY_STORAGE_KEY);
  if (raw === null) return null;
  try {
    const visit = JSON.parse(raw);
    if (visit?.version === 1 && typeof visit.id === 'string' && visit.id
      && Array.isArray(visit.members) && visit.members.length <= VISIT_LIMIT
      && visit.members.every(member => validPaper(member?.paper))
      && new Set(visit.members.map(member => member.paper.item_id)).size === visit.members.length) return visit;
  } catch { /* Preserve invalid initialization as an error, not an automatic new selection. */ }
  return { id: 'unreadable', invalid: true, members: [] };
}

// The optional archive can exceed the browser's storage quota. Keep it in the
// visit cache for navigation; a browser reload preserves only the recent pool.
export function serializeTodayVisit(visit) {
  const { archive: _archive, ...recent } = visit;
  if (!recent.preparation?.review_activity) return JSON.stringify(recent);
  const { review_activity: _activity, ...preparation } = recent.preparation;
  return JSON.stringify({ ...recent, preparation });
}

// The same owner publishes Today and shared-reader feedback. A stale selection
// response cannot replace another tab's newer shortlist; carried request IDs can
// still receive their own acknowledgement, without replacing any other member.
export function updateTodayVisit(client, transform, expectedId) {
  const cached = client.getQueryData(TODAY_VISIT_QUERY);
  const stored = readTodayVisit();
  // A promotion in another tab appends a member without changing the visit ID.
  const current = stored && (stored.id !== cached?.id || stored.members.length > cached.members.length) ? stored : cached;
  if (expectedId !== undefined && (current?.id || null) !== expectedId) {
    client.setQueryData(TODAY_VISIT_QUERY, current);
    return { updated: false };
  }
  if (!current && expectedId === undefined) return { updated: false };
  const next = transform(current);
  if (!next) return { updated: false };
  const serialized = serializeTodayVisit(next);
  // A refetch that changed nothing must not write storage or publish a new object: every
  // write re-renders the slate and wakes other tabs through the `storage` event (3 s polling
  // while a carried action resolves would do that forever).
  if (current && cached?.id === current.id && next.archive === current.archive
    && serialized === serializeTodayVisit(current) && readStorage(TODAY_STORAGE_KEY) === serialized) {
    return { updated: true, saved: true };
  }
  const saved = writeStorage(TODAY_STORAGE_KEY, serialized) && readStorage(TODAY_STORAGE_KEY) === serialized;
  if (!saved && current && next.id !== current.id) return { updated: false, saved: false };
  client.setQueryData(TODAY_VISIT_QUERY, next);
  return { updated: true, saved };
}

export function startTodayReviewAction(client, visitId, itemKey, priority) {
  if (!visitId) throw new Error('Return to Today before submitting a decision from this link.');
  if (client.isMutating({ mutationKey: ['today-selection'] })) throw new Error('Wait for the new shortlist before submitting a decision.');
  const action = { id: crypto.randomUUID(), kind: 'review', priority, phase: 'unconfirmed' };
  let promoted = false;
  const result = updateTodayVisit(client, current => {
    const member = current.members.find(row => row.paper.stable_feed_key === itemKey);
    if (member) return { ...current, members: current.members.map(row => row === member ? { ...row, action } : row) };

    const row = [...(current.overflow ?? []), ...(current.unreviewed ?? []), ...(current.archive?.rows ?? [])]
      .find(paper => paper.stable_feed_key === itemKey);
    if (!row) return null;
    const paper = row.role ? row : { ...row, role: 'unreviewed' };
    if (current.members.length >= VISIT_LIMIT) throw new Error(`Your shortlist is full (${VISIT_LIMIT}). Decide or remove a card first.`);
    if (!validPaper(paper) || current.members.some(row => row.paper.item_id === paper.item_id)) return null;
    promoted = true;
    return { ...current, members: [...current.members, { paper, selectionPolicy: current.selectionPolicy ?? current.members[0]?.selectionPolicy ?? null,
      selectionId: current.id, facts: null, action }] };
  }, visitId);
  if (!result.updated) throw new Error('This Today shortlist changed. Return to Today before submitting a decision.');
  // The new membership gets its own query. Invalidate retained snapshots without refetching old IDs.
  if (promoted) client.invalidateQueries({ queryKey: TODAY_MEMBERS_QUERY, refetchType: 'none' });
  return action.id;
}

export function finishTodayReviewAction(client, actionId, response, error) {
  if (!actionId) return;
  let refused = false;
  try { refused = ['review_required', 'validation_error', 'not_found'].includes(JSON.parse(error?.body)?.error); } catch { /* Unknown effects. */ }
  const saved = [];
  updateTodayVisit(client, current => ({ ...current, members: current.members.map(member => {
    if (member.action?.id !== actionId) return member;
    const acknowledged = member.action.priority === null
      ? ['number', 'boolean'].includes(typeof response?.deleted) : Number.isInteger(response?.id);
    const problem = error?.message || response?.add_error || response?.label_error || response?.note_error || response?.reject_tag_error || null;
    const replied = acknowledged && !response.saved_offline;
    // A saved decision shows on the card at once (as when deciding on Today); the members
    // refetch then replaces these facts with the server's.
    const facts = replied && !refused && !problem && member.facts ? { ...member.facts, user_priority: member.action.priority } : member.facts;
    if (facts !== member.facts) saved.push([member.paper.item_id, member.action.priority]);
    return { ...member, facts, action: { ...member.action,
      phase: refused ? 'refused' : replied ? 'replied' : 'unconfirmed', error: problem,
    } };
  }) }));
  // The cached members reply (kept for revalidate-on-return) must not re-apply the old facts.
  client.setQueriesData({ queryKey: TODAY_MEMBERS_QUERY }, data => (data?.members ? { ...data, members: data.members.map(row => {
    const hit = saved.find(([id]) => id === row.item_id);
    return hit ? { ...row, user_priority: hit[1] } : row;
  }) } : data));
}

export function matchesMember(paper, facts) {
  return facts?.available === true && facts.item_id === paper.item_id
    && (facts.item_key === paper.item_key || (paper.role === 'unreviewed' && paper.item_key === undefined))
    && (facts.stable_feed_key || '') === (paper.stable_feed_key || '');
}

// A parked Add: the decision is saved but the item is not in Zotero (the write was refused,
// usually because Zotero was open). Nothing retries it; the owner applies it in Ops › Feed review.
export const memberParked = member => member.facts?.zotero_sync_status === 'pending';

// Only something that can still resolve by itself justifies polling: a parked Add cannot.
export function memberInFlight(member) {
  if (!memberParked(member)) return memberNeedsCarry(member);
  return member.action?.phase === 'unconfirmed'
    || Boolean(member.facts.note_delivery?.pending && member.facts.note_delivery.target_key);
}

// The owner has decided this paper (Today pill, paper page, or a bulk Add / Not interested). It stays in
// the retained visit for identity and carry, but no longer renders as a card.
export const memberDecided = member => Boolean(member.facts?.user_priority
  || member.facts?.decision === 'user_rejected' || member.facts?.decision === 'user_approved'
  || member.facts?.materialized_zotero_key || memberParked(member));

export function memberNeedsCarry(member) {
  const facts = member.facts;
  const action = member.action;
  if (facts?.zotero_sync_status === 'pending') return true;
  if (facts?.note_delivery?.pending && facts.note_delivery.target_key) return true;
  if (action?.failure?.code === 'review_required' || action?.phase === 'refused') return false;
  if (!action) return false;
  if (!matchesMember(member.paper, facts)) return !facts; // a status read that does not match can never resolve
  if (action.kind === 'review') {
    return action.phase !== 'replied' || Boolean(action.error)
      || (facts.user_priority || null) !== action.priority;
  }
  if (facts.user_priority === 'dont_read' || facts.zotero_sync_status === 'cancelled') {
    // A terminal Trash reply confirms that best-effort read marking has finished,
    // not necessarily succeeded. A lost reply requires actual read-mark evidence.
    return action.kind === 'trash' && action.phase !== 'replied' && !facts.read_time_marked_at;
  }
  if (action.kind === 'add' && facts.materialized_zotero_key) {
    return facts.note_delivery?.pending !== false;
  }
  return true;
}

export function createTodayVisit(slate, previous) {
  if (!Array.isArray(slate?.papers) || slate.papers.length > VISIT_LIMIT || !slate.papers.every(validPaper)) {
    throw new Error('The selection response is invalid; the previous shortlist was kept.');
  }
  const id = slate.slate_id || crypto.randomUUID(); // the logged slate id joins exposure events
  const members = previous?.members.filter(memberNeedsCarry) || [];
  const seenIds = new Set(members.map(member => member.paper.item_id));
  const seenKeys = new Set(members.flatMap(member => [member.paper.item_key, member.paper.stable_feed_key]).filter(Boolean));
  for (const paper of slate.papers) {
    if (members.length === VISIT_LIMIT) break;
    if (seenIds.has(paper.item_id) || seenKeys.has(paper.item_key)
      || (paper.stable_feed_key && seenKeys.has(paper.stable_feed_key))) continue;
    members.push({ paper, selectionPolicy: slate.selection_policy, selectionId: id, facts: null, action: null });
    seenIds.add(paper.item_id);
    seenKeys.add(paper.item_key);
    if (paper.stable_feed_key) seenKeys.add(paper.stable_feed_key);
  }
  // Carried actions still own active slots; their displaced analyzed picks remain browseable.
  const overflow = [...slate.papers.filter(p => !seenIds.has(p.item_id)), ...(slate.overflow ?? [])];
  return { version: 1, id, createdAt: new Date().toISOString(), members, preparation: slate.preparation ?? null,
    unreviewed: (slate.unreviewed ?? []).map(paper => ({ ...paper, role: 'unreviewed' })),
    overflow, funnel: slate.funnel, cardPreview: slate.card_preview,
    selectionPolicy: slate.selection_policy, revealed: VISIT_LIMIT };
}

// The counts below describe the last selection, not the live run.
export function preparationProgressText(preparation) {
  if (!preparation || !(preparation.left > 0)) return null;
  return `At selection: ${preparation.ready} analyzed papers ready, ${preparation.left} ${
    preparation.running ? 'still being analyzed' : 'not analyzed yet'}.`;
}

export function livePreparationText(progress, now) {
  if (!progress) return 'Analyzing papers…';
  const { index, total, title, step, started_at, avg_seconds } = progress;
  const minutes = Math.max(0, Math.floor((now - Date.parse(started_at)) / 60000));
  const elapsed = Number.isFinite(minutes) ? `${minutes || 'Less than 1'} min so far` : null;
  const detail = [step?.replace(/…$/, ''), elapsed].filter(Boolean).join(', ');
  const average = avg_seconds == null ? '' : ` About ${formatDuration(avg_seconds)} per paper.`;
  return `Analyzing papers: ${index} of ${total}${title ? `. Now: ${title}` : ''}${detail ? ` (${detail})` : ''}.${average} Press New Shortlist to include finished ones.`;
}

export function preparationText(preparation, llm) {
  const { failed, reason, provider } = preparation || {};
  if (failed > 0) return `${failed} ${failed === 1 ? 'paper' : 'papers'} could not be analyzed: ${reason}`;
  // Setup already checked the deep-review route. Don't add another probe or reuse its raw error.
  if (llm?.reachability !== 'unreachable' || !provider?.model || llm.default_model !== provider.model) return null;
  const identity = [provider.model, provider.host].filter(Boolean).join(' at ');
  return `The review model (${identity}) could not be reached.`;
}

const NOT_RECOMMENDED = {
  no_current_review: 'its review is no longer current',
  source_unavailable: 'full text is unavailable',
  quality_not_assessed: 'quality was not assessed',
  quality_excluded: 'quality was flagged',
  dont_read: 'not worth reading',
};

// Selection-time recommendation, with a current-facts downgrade for analyzed picks.
export function recommendationView(paper, current) {
  const selected = paper.recommendation;
  if (!selected?.eligible) return null;
  if (current && current.eligible === false) {
    return { ...selected, withdrawn: `No longer recommended: ${NOT_RECOMMENDED[current.reason] || current.reason}.` };
  }
  return { ...selected, ...(current?.eligible ? current : {}), withdrawn: null };
}

export function applyMemberFacts(visit, response) {
  if (!Array.isArray(response?.members) || response.members.length !== visit.members.length) {
    throw new Error('Member status is incomplete. No papers were replaced.');
  }
  const facts = new Map(response.members.map(member => [member.item_id, member]));
  if (facts.size !== visit.members.length || visit.members.some(member => !facts.has(member.paper.item_id))) {
    throw new Error('Member status returned different identities. No papers were replaced.');
  }
  return { ...visit, members: visit.members.map(member => {
    const current = facts.get(member.paper.item_id);
    return { ...member, facts: matchesMember(member.paper, current) ? current : {
      item_id: member.paper.item_id, available: false,
      reason: current.available === false ? current.reason : 'identity_changed',
    } };
  }) };
}

export function actionReply(action, response, id) {
  const count = response?.[action.kind === 'add' ? 'added' : 'trashed'];
  if (!Number.isInteger(count) || count < 0 || count > action.ids.length || !Array.isArray(response?.failed)
    || !response.failed.every(item => Number.isSafeInteger(item?.id) && action.ids.includes(item.id))
    || (response.note_mirrors !== undefined && (!Array.isArray(response.note_mirrors)
      || !response.note_mirrors.every(item => Number.isSafeInteger(item?.id) && action.ids.includes(item.id))))
    || !Number.isInteger(response.failed_count) || response.failed_count !== response.failed.length) {
    return { ...action, phase: 'unconfirmed', error: 'Action reply was incomplete; refresh status before retrying.' };
  }
  return { ...action, phase: 'replied', failure: response.failed.find(item => item.id === id) || null,
    note: response.note_mirrors?.find(item => item.id === id) || null,
    readError: response.marked_read_error || null,
    fulltext: response.fulltext || null };
}

const STALE_TEXT = {
  offline: 'Offline: showing the last known status.',
  unavailable: 'Status unavailable: showing the last known status.',
};

// `staleReason` (false | 'offline' | 'unavailable'; `true` means 'offline'): retained, non-invalidated
// facts whose refetch is paused (browser offline) or failed. Content stays readable with one
// explanatory line; `fresh` stays false so no action is enabled or queued.
export function memberPresentation(member, fresh, staleReason = false) {
  const reason = staleReason === true ? 'offline' : staleReason;
  const facts = member.facts;
  const action = member.action;
  const available = matchesMember(member.paper, facts);
  const rejected = facts?.user_priority === 'dont_read' || facts?.decision === 'user_rejected';
  const materialized = Boolean(facts?.materialized_zotero_key);
  const pending = facts?.zotero_sync_status === 'pending';
  const unresolved = memberNeedsCarry(member);
  // No boilerplate before a decision (#37/T08): the status line appears only once
  // the owner has acted or a side-effect is pending.
  let text = '';
  if (rejected) text = 'Decision saved: don’t read.';
  else if (materialized) text = 'Zotero item recorded.';
  else if (pending) text = 'Decision saved. Not in Zotero yet: Zotero must be closed to add it.';
  else if (facts?.user_priority) text = `Decision saved: ${facts.user_priority.replaceAll('_', ' ')}.`;
  if (facts?.note_delivery?.pending && facts.note_delivery.target_key) text += ' Note delivery pending.';
  const settledText = text; // anything appended below is a problem the owner must still see
  if (action?.failure) text += ` ${action.failure.error || 'Action failed.'}`;
  if (action?.phase === 'unconfirmed') text += ' Previous action reply unconfirmed; current facts are shown separately.';
  if (action?.error) text += ` ${action.error}`;
  if (action?.readError) text += ` Feed read marking failed: ${action.readError}`;
  if (action?.note?.note_error && facts?.note_delivery?.pending !== false) text += ` Note: ${action.note.note_error}.`;
  const attachment = Array.isArray(action?.fulltext?.outcomes)
    ? action.fulltext.outcomes.find(outcome => outcome?.item_key === facts?.materialized_zotero_key) : null;
  if (attachment && !String(attachment.status || '').startsWith('attached_') && attachment.status !== 'skipped_has_pdf') {
    text += ` Optional full text unavailable: ${attachment.reason || attachment.status}.`;
  }
  if (action?.fulltext?.error) text += ` Batch reported optional full text unavailable: ${action.fulltext.error}`;
  let showReason = false;
  if (!fresh && !(reason && facts)) text = facts
    ? (text ? `Updating status. Last known: ${text}` : 'Updating status…')
    : 'Loading this paper…';
  else {
    if (!available) text = 'This member is unavailable or its identity changed. No replacement was selected.';
    showReason = !fresh;
  }
  // Offline/unavailable is not a problem for the owner: compare before appending the reason line.
  const problem = text !== settledText;
  if (showReason) text = text ? `${text} ${STALE_TEXT[reason]}` : STALE_TEXT[reason];
  const handled = rejected || materialized || Boolean(facts?.user_priority)
    || ['selected', 'black_swan', 'user_approved', 'dedup_library', 'dedup_processed'].includes(facts?.decision);
  const canRetry = fresh && available && unresolved && ['add', 'trash'].includes(action?.kind)
    && (action.phase === 'replied' || materialized || (rejected && action.kind === 'trash'));
  return {
    text, unresolved, canRetry,
    // A decided card leaves the slate (#206) unless something about it needs the owner's eye.
    leaves: available && memberDecided(member) && !problem && (!canRetry || pending),
    selectable: fresh && available && !handled && !unresolved,
    // A review already seen stays ready while status refreshes (no flash after Add/verdict);
    // reviewKnown says whether "no review" is a fact, not a refresh in flight.
    reviewReady: available && facts.review_ready === true,
    reviewKnown: fresh && available,
    recommendation: fresh && available ? facts.recommendation ?? null : null,
  };
}

export function todayPaperUrl(key, visitId, { autoRun = false } = {}) {
  const query = new URLSearchParams({ from: 'today', visit: visitId });
  if (!autoRun) query.set('autoRun', 'false');
  return `/paper/${encodeURIComponent(key)}?${query}`;
}
