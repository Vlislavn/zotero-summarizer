import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { addToLibrary, fetchDailyMembers, fetchDailySlate, submitDailyVerdict, trashPapers, undoDailyVerdict } from '../api/dailyApi.js';
import { readStorage } from '../utils/safeStorage.js';
import { seedTodayEvidence } from '../components/today/useTodayEvidence.js';
import {
  TODAY_MEMBERS_QUERY, TODAY_STORAGE_KEY, TODAY_VISIT_QUERY, VISIT_LIMIT,
  actionReply, applyMemberFacts, createTodayVisit, memberInFlight, memberNeedsCarry, memberParked, memberPresentation, readTodayVisit, serializeTodayVisit, updateTodayVisit,
} from '../utils/todayVisit.js';

export default function useTodayVisit(enabled, awaitingStatus = false) {
  const client = useQueryClient();
  const activeActions = useIsMutating({ mutationKey: ['today-action'] });
  const activeSelections = useIsMutating({ mutationKey: ['today-selection'] });
  const [persistenceFailed, setPersistenceFailed] = useState(() => {
    const cached = client.getQueryData(TODAY_VISIT_QUERY);
    return Boolean(cached && !cached.invalid && readStorage(TODAY_STORAGE_KEY) !== serializeTodayVisit(cached));
  });
  const visitQuery = useQuery({
    queryKey: TODAY_VISIT_QUERY, queryFn: readTodayVisit, initialData: readTodayVisit,
    enabled: false, staleTime: Infinity, gcTime: Infinity,
  });
  const visit = visitQuery.data;
  const update = useCallback((transform, expectedId) => {
    const result = updateTodayVisit(client, transform, expectedId);
    if (result.saved !== undefined) setPersistenceFailed(!result.saved);
    return result;
  }, [client]);

  useEffect(() => {
    const changed = event => {
      if (event.key === TODAY_STORAGE_KEY || event.key === null) {
        client.setQueryData(TODAY_VISIT_QUERY, readTodayVisit());
      }
    };
    window.addEventListener('storage', changed);
    return () => window.removeEventListener('storage', changed);
  }, [client]);

  const memberIds = useMemo(() => visit?.members.map(member => member.paper.item_id) ?? [], [visit?.members]);
  const membersKey = [...TODAY_MEMBERS_QUERY, visit?.id, memberIds];
  const membersQuery = useQuery({
    queryKey: membersKey,
    enabled: enabled && Boolean(visit && !visit.invalid && memberIds.length),
    queryFn: async ({ signal }) => {
      const response = await fetchDailyMembers(memberIds, signal);
      applyMemberFacts(visit, response); // Reject incomplete/foreign response sets before cache publication.
      return response;
    },
    // No refetch on window focus: returning from Safari/another app must NOT flip
    // every card to "Status not current" and disable it (#37/T16). Status refreshes
    // on mount, reconnect, explicit Refresh, and while a carried action resolves.
    refetchOnMount: 'always', refetchOnWindowFocus: false, refetchOnReconnect: 'always',
    refetchInterval: visit?.members.some(memberInFlight) ? 3000 : false,
    // Keep the last result across navigation (stale-while-revalidate): a return from the
    // paper page shows it at once while the mount refetch revalidates. An invalidated
    // entry (verdict/review finished elsewhere, explicit Refresh) is NOT trusted below.
    gcTime: 5 * 60 * 1000,
  });
  const membersInvalidated = Boolean(client.getQueryState(membersKey)?.isInvalidated);
  useEffect(() => {
    if (!membersQuery.data || !visit?.id) return;
    // A verdict can append a member between this render and the persistence effect.
    update(current => current.members.length === memberIds.length
      && current.members.every((member, index) => member.paper.item_id === memberIds[index])
      ? applyMemberFacts(current, membersQuery.data) : null, visit.id);
  }, [membersQuery.data, membersQuery.dataUpdatedAt, memberIds, visit?.id, update]);
  const effectiveVisit = useMemo(() => membersQuery.data && visit && !visit.invalid
    ? applyMemberFacts(visit, membersQuery.data) : visit, [visit, membersQuery.data]);
  // Retained data is trusted unless explicitly invalidated: our own revalidation (in-flight or failed
  // refetch) must not blank and disable the slate. query-core flags `isInvalidated` on a failed
  // background refetch too, so an error keeps the facts (shown as «Status unavailable», actions disabled).
  const retained = Boolean(visit && !visit.invalid && visit.members.length
    && membersQuery.data !== undefined && (!membersInvalidated || membersQuery.isError));
  const paused = membersQuery.fetchStatus === 'paused';
  // A rejected refetch keeps `data` (throwOnError:false), so it is excluded explicitly.
  const fresh = Boolean(visit && !visit.invalid && (!visit.members.length
    || (retained && !paused && !membersQuery.isError)));
  // Paused (browser offline) or failed refetch with trusted retained facts: show them, keep actions disabled.
  const staleReason = retained && !fresh && (paused ? 'offline' : 'unavailable');
  // The first status read of this page load is still in flight: the stored facts may be stale (decided
  // elsewhere), so rendering the stored cards would flash them and then drop them. Offline ('paused') and
  // failed ('idle') reads keep showing the stored cards with their Offline / unavailable line. The same holds
  // while the setup status the read waits for is still loading (`awaitingStatus`).
  const checking = Boolean(visit && !visit.invalid && visit.members.length
    && membersQuery.data === undefined && (membersQuery.fetchStatus === 'fetching' || awaitingStatus));

  const selection = useMutation({
    mutationKey: ['today-selection'],
    mutationFn: previous => client.fetchQuery({
      queryKey: ['today-selection', previous?.id || 'initial'],
      queryFn: () => fetchDailySlate({ K: VISIT_LIMIT, lookback_hours: 168 }),
      staleTime: 0, gcTime: 0, retry: false,
    }),
    onSuccess: (response, previous) => {
      const result = update(current => createTodayVisit(response, current), previous?.id || null);
      if (!result.updated && result.saved === false) throw new Error('New shortlist could not be saved; the previous shortlist was kept.');
      if (result.updated) seedTodayEvidence(client, client.getQueryData(TODAY_VISIT_QUERY).id, response);
    },
    retry: false,
  });
  useEffect(() => {
    if (enabled && !visit && selection.isIdle) selection.mutate(null);
  }, [enabled, visit, selection]);

  const archive = useMutation({
    mutationFn: () => fetchDailySlate({ K: VISIT_LIMIT, older: true }),
    onSuccess: (slate, visitId) => {
      const result = update(current => ({ ...current, archive: {
        id: slate.slate_id, rows: [...slate.papers, ...slate.overflow, ...slate.unreviewed],
        funnel: slate.funnel, cardPreview: slate.card_preview, revealed: VISIT_LIMIT,
      } }), visitId);
      if (result.updated) seedTodayEvidence(client, visitId, slate, true);
    },
    retry: false,
  });
  const reveal = older => update(current => older
    ? { ...current, archive: { ...current.archive, revealed: current.archive.revealed + VISIT_LIMIT } }
    : { ...current, revealed: (current.revealed ?? VISIT_LIMIT) + VISIT_LIMIT }, visit?.id);

  // Revalidate without marking the cache untrusted (invalidate would set isInvalidated and blank the slate).
  const refresh = useCallback(() => client.refetchQueries({ queryKey: TODAY_MEMBERS_QUERY, type: 'active' }), [client]);
  const actionMutation = useMutation({
    mutationKey: ['today-action'],
    mutationFn: request => request.kind === 'add'
      ? addToLibrary(request.ids, request.collectionKey) : trashPapers(request.ids),
    onSuccess: (response, request) => {
      update(current => ({ ...current, members: current.members.map(member => member.action?.id === request.id
        ? { ...member, action: actionReply(member.action, response, member.paper.item_id) } : member) }));
    },
    onError: (error, request) => {
      let code;
      try { code = JSON.parse(error.body)?.error; } catch { /* A missing reply has unknown effects. */ }
      const refused = ['validation_error', 'not_found', 'invalid_collection', 'review_required'].includes(code);
      update(current => ({ ...current, members: current.members.map(member => member.action?.id === request.id
        ? { ...member, action: { ...member.action, phase: refused ? 'refused' : 'unconfirmed', error: error.message } }
        : member) }));
    },
    onSettled: refresh,
    retry: false,
  });
  const act = useCallback((kind, ids, collectionKey = '', retry = false) => {
    if (!fresh || activeActions || activeSelections || !ids.length) return;
    const selected = effectiveVisit.members.filter(member => ids.includes(member.paper.item_id));
    if (selected.length !== ids.length || selected.some(member => {
      const state = memberPresentation(member, fresh);
      return retry ? !state.canRetry || member.action.kind !== kind : !state.selectable;
    })) return;
    const request = { id: crypto.randomUUID(), kind, ids, collectionKey, phase: 'unconfirmed' };
    if (update(current => ({ ...current, members: current.members.map(member => ids.includes(member.paper.item_id)
      ? { ...member, action: request } : member) }), effectiveVisit.id).updated) actionMutation.mutate(request);
  }, [fresh, actionMutation, activeActions, activeSelections, effectiveVisit, update]);

  // Per-card decision (#37): one-tap must/should/could/Not interested + optional reason chips,
  // written through the Today verdict endpoint; undo retracts the row. The decision
  // persists in the DB (facts.user_priority, shown after the next members refresh)
  // and is reflected optimistically on the card by the mutation's pending state.
  const decisionMutation = useMutation({
    mutationKey: ['today-action'],
    mutationFn: request => request.kind === 'undo'
      ? undoDailyVerdict(request.itemId)
      : submitDailyVerdict({ itemId: request.itemId, priority: request.priority, chips: request.chips }),
    // The undone decision's carried review action no longer matches the server facts and would hold the card.
    onSuccess: (_response, request) => {
      update(current => ({ ...current, browseDecided: request.kind === 'undo'
        ? (current.browseDecided ?? []).filter(id => id !== request.itemId)
        : [...new Set([...(current.browseDecided ?? []), request.itemId])],
      members: request.kind === 'undo' ? current.members.map(member =>
        member.paper.item_id === request.itemId ? { ...member, action: null } : member) : current.members }));
    },
    onSettled: refresh,
    retry: false,
  });
  // Both return whether the write started (a write already running refuses the next one).
  const decide = useCallback((itemId, priority, chips = [], callbacks) => {
    if (busyRef.current) return false;
    decisionMutation.mutate({ kind: 'decide', itemId, priority, chips }, callbacks);
    return true;
  }, [decisionMutation]);
  const undoDecision = useCallback((itemId, callbacks) => {
    if (busyRef.current) return false;
    decisionMutation.mutate({ kind: 'undo', itemId }, callbacks);
    return true;
  }, [decisionMutation]);

  // Selection (checkbox ticks) lives in the retained visit so it survives a round
  // trip to the paper page and a reload (#37/F07); a new shortlist starts empty.
  const selectedIds = useMemo(() => new Set(effectiveVisit?.selected || []), [effectiveVisit]);
  const setSelected = useCallback(ids => update(current => ({ ...current, selected: [...ids] }), effectiveVisit?.id),
    [update, effectiveVisit?.id]);
  const toggleSelect = useCallback(id => {
    const next = new Set(effectiveVisit?.selected || []);
    if (next.has(id)) next.delete(id); else next.add(id);
    setSelected(next);
  }, [effectiveVisit, setSelected]);

  const carryCount = effectiveVisit?.members.filter(memberNeedsCarry).length || 0; // slots held by retained cards
  const inFlightCount = effectiveVisit?.members.filter(memberInFlight).length || 0;
  const parkedCount = effectiveVisit?.members.filter(member => memberParked(member) && !memberInFlight(member)).length || 0;
  const busy = Boolean(activeActions || activeSelections);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  return {
    visit: effectiveVisit, fresh, checking, staleReason, busy, carryCount, inFlightCount, parkedCount, persistenceFailed,
    loading: (!visit && selection.isPending) || checking, renewing: selection.isPending,
    selectionError: selection.error, statusError: membersQuery.error,
    actionError: actionMutation.error || decisionMutation.error,
    canRenew: enabled && !busy && carryCount < VISIT_LIMIT && (!visit || visit.invalid || fresh),
    renew: () => selection.mutate(effectiveVisit || null), refresh, act,
    retry: member => act(member.action.kind, [member.paper.item_id], member.action.collectionKey, true),
    decide, undoDecision, decisionPending: decisionMutation.isPending,
    reveal, loadArchive: () => archive.mutate(visit.id), archivePending: archive.isPending, archiveError: archive.error,
    selectedIds, toggleSelect, setSelected,
  };
}
