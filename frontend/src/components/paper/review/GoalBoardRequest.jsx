import { useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchGoalBoardStatus, startGoalBoard } from '../../../api/libraryApi.js';
import Button from '../../ui/Button.jsx';
import Spinner from '../../ui/Spinner.jsx';

const ERRORS = {
  review_needed: 'Refresh the review before showing the goal board.',
  no_goals: 'Add research goals in Settings first.',
  busy: 'Another review or goal board is running. Try again when it finishes.',
  review_changed: 'The review changed. Try again.',
};

export default function GoalBoardRequest({ itemKey }) {
  const client = useQueryClient();
  const key = ['goal-board', itemKey];
  const status = useQuery({
    queryKey: key, queryFn: () => fetchGoalBoardStatus(itemKey),
    retry: false, refetchOnWindowFocus: false, networkMode: 'always',
    refetchInterval: (q) => !q.state.error && q.state.data?.status === 'running' ? 3000 : false,
  });
  const start = useMutation({
    mutationFn: () => startGoalBoard(itemKey), networkMode: 'always',
    onMutate: () => client.cancelQueries({ queryKey: key }),
    onSuccess: (data) => client.setQueryData(key, data),
  });
  const ready = status.data?.status === 'ready';
  useEffect(() => {
    if (ready) client.invalidateQueries({ queryKey: ['paper-detail', itemKey] });
  }, [client, itemKey, ready]);

  const loading = start.isPending || (!status.isError && status.data?.status === 'running');
  const error = start.isError || status.isError ? 'Could not reach the server. Try again.'
    : status.data?.status === 'error' ? ERRORS[status.data.reason] || 'Could not build the goal board. Try again.' : null;
  return (
    <div className="space-y-2">
      <Button size="sm" className="min-h-11" disabled={loading} onClick={() => start.mutate()}>
        Show goal board
      </Button>
      {loading && <p role="status" className="flex items-center gap-2 text-slate-600"><Spinner size="sm" color="slate" /> Building the goal board…</p>}
      {!loading && error && <p role="alert" className="text-amber-800">{error}</p>}
    </div>
  );
}
