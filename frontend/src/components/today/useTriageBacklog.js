import { useEffect, useRef } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { triggerTriageBacklog, getTriageStatus } from '../../api/dailyApi.js';

function triageLabel(query, draining, status) {
  if (query.isError) return 'Triage status unavailable';
  if (query.isPending) return 'Checking triage status…';
  if (!draining) return 'Triage backlog';
  if (!status?.running || !status.phase) return 'Sorting the backlog…';
  const { phase, phase_index, phase_total, scored, queued, elapsed_seconds } = status;
  const counts = queued == null ? `${scored} scored` : `${scored} of ${queued} scored`;
  const clock = `${Math.floor(elapsed_seconds / 60)}:${String(elapsed_seconds % 60).padStart(2, '0')}`;
  return ['Sorting the backlog', `step ${phase_index} of ${phase_total}: ${phase}`, phase !== 'fetching feeds' && counts, clock]
    .filter(Boolean).join(' · ');
}

// The optional feed-backlog triage: polled status, the trigger, and a members refresh when a run ends.
export default function useTriageBacklog(enabled, refresh) {
  const query = useQuery({
    queryKey: ['triage-status'], queryFn: getTriageStatus, enabled,
    refetchInterval: ({ state }) => (state.data?.running || state.data?.preparation?.running
      || state.status === 'error') ? 3000 : false,
  });
  const status = query.data;
  const unknown = query.isPending || query.isError;
  const running = !unknown && Boolean(status?.running);
  const mutation = useMutation({ mutationFn: triggerTriageBacklog, onSuccess: () => query.refetch() });
  const draining = mutation.isPending || running;
  const previousRunning = useRef(false);
  useEffect(() => {
    if (unknown) return;
    if (previousRunning.current && !running) refresh();
    previousRunning.current = running;
  }, [running, unknown, refresh]);
  return { query, status, unknown, running, mutation, draining, label: triageLabel(query, draining, status) };
}
