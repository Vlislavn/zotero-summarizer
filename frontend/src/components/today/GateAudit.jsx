import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchDailyGateAudit, submitDailyVerdict } from '../../api/dailyApi.js';
import PaperCard from './PaperCard.jsx';

const auditKey = ['daily-gate-audit'];

export default function GateAudit() {
  const [open, setOpen] = useState(false);
  const client = useQueryClient();
  const draw = useQuery({ queryKey: auditKey, enabled: open,
    queryFn: ({ signal }) => fetchDailyGateAudit(signal), retry: false });
  const rating = useMutation({
    mutationFn: ({ itemId, priority }) => submitDailyVerdict({ itemId, priority, surface: 'gate_audit' }),
    onSuccess: (_, { itemId, priority }) => client.setQueryData(auditKey, data => data && ({
      ...data, papers: data.papers.map(paper => paper.item_id === itemId ? { ...paper, user_priority: priority } : paper),
    })),
  });
  const papers = draw.data?.papers ?? [];
  const rated = papers.filter(paper => paper.user_priority).length;
  return <details onToggle={event => setOpen(event.currentTarget.open)} className="mt-6 rounded-xl border border-slate-200 bg-white">
    <summary className="min-h-11 cursor-pointer px-3 py-3 text-sm font-medium text-slate-900">
      Spot-check (10 rejected papers)
      {draw.data && <span aria-live="polite" className="ml-2 text-xs font-normal text-slate-600">
        rated {rated} of {papers.length} today
      </span>}
    </summary>
    {open && <div className="space-y-3 px-3 pb-3">
      <p className="text-sm text-slate-600">Papers the filter threw away. Rate them so we can measure what it loses.</p>
      {draw.isLoading && <p role="status" className="text-sm text-slate-600">Loading today’s spot-check…</p>}
      {draw.isError && <p role="alert" className="text-sm text-slate-700">Couldn’t load today’s spot-check.{' '}
        <button type="button" className="min-h-11 underline" onClick={() => draw.refetch()}>Try again</button>
      </p>}
      {rating.isError && <p role="alert" className="text-sm text-slate-700">Couldn’t save that rating.{' '}
        <button type="button" className="min-h-11 underline" onClick={() => { rating.reset(); draw.refetch(); }}>Refresh spot-check</button>
      </p>}
      {draw.data && papers.length === 0 && <p className="text-sm text-slate-600">No papers available for today’s spot-check.</p>}
      {papers.map(paper => <PaperCard key={paper.item_id} blindAudit paper={{ ...paper, url: paper.link, feed_name: paper.source }}
        busy={rating.isPending} onDecide={(itemId, priority) => rating.mutate({ itemId, priority })} />)}
    </div>}
  </details>;
}
