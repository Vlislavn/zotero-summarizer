import { useSyncExternalStore } from 'react';
import { focusManager, onlineManager, useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchDailyEvidence } from '../../api/dailyApi.js';

const evidenceKey = id => ['today-evidence', id];
const focused = () => focusManager.isFocused();
const online = () => onlineManager.isOnline();

function active(run) {
  if (!run?.enabled || run.stopped_reason) return false;
  // With a worker count, zero between papers doesn't mean the queue has drained.
  return typeof run.running === 'boolean' ? run.running : run.running > 0 || run.done + run.unavailable < run.total;
}

// A triage-status read can discover a new run without reopening/reselecting a
// saved shortlist. Do not let an older read restart a completed batch poll.
function latestRun(data, updatedAt, triage) {
  const known = triage.data?.evidence_run;
  return known && (!data || triage.dataUpdatedAt > updatedAt) ? known : data?.evidence_run;
}

// A poll must not replace the shortlist, write its browser storage or record
// another exposure. Keep evidence in a separate query keyed by the visit.
export function seedTodayEvidence(client, id, slate, archive = false) {
  if (!slate.evidence_run) return;
  client.setQueryData(evidenceKey(id), cached => ({
    ...cached,
    evidence: archive ? { ...cached?.evidence, ...slate.evidence } : slate.evidence ?? cached?.evidence,
    evidence_run: slate.evidence_run,
    finalized: slate.evidence ? false : cached?.finalized,
  }));
}

function pollKeys(visit) {
  // Poll the frozen pool rather than just the current page/filter, so reveal
  // can show the finished result even after polling has stopped.
  const papers = [...visit.members.map(member => member.paper), ...visit.overflow ?? [], ...visit.unreviewed ?? []];
  return new Set(papers.map(paper => paper.stable_feed_key).filter(Boolean));
}

function pendingKeys(evidence) {
  return Object.keys(evidence ?? {}).filter(key => ['queued', 'running'].includes(evidence[key]?.state));
}

function keyBatches(keys) {
  const batches = [];
  let batch = [], size = 0;
  for (const key of keys) {
    if (batch.length === 500 || size + key.length + 1 > 32_768) {
      batches.push(batch);
      batch = [];
      size = 0;
    }
    size += key.length + Number(batch.length > 0);
    batch.push(key);
  }
  return [...batches, batch]; // An empty batch can still read the run summary.
}

export default function useTodayEvidence(enabled, visit, triage) {
  const client = useQueryClient();
  const queryKey = evidenceKey(visit?.id);
  const visible = useSyncExternalStore(focusManager.subscribe, focused);
  const connected = useSyncExternalStore(onlineManager.subscribe, online);
  const runAt = state => latestRun(state?.data, state?.dataUpdatedAt, triage);
  const needsFinal = state => !state?.data?.finalized && pendingKeys(state?.data?.evidence).length > 0;
  const shouldPoll = state => active(runAt(state)) || needsFinal(state);
  const query = useQuery({
    queryKey,
    enabled: query => Boolean(enabled && visit && !visit.invalid && visible && connected && shouldPoll(query.state)),
    queryFn: async ({ signal }) => {
      const previous = client.getQueryState(queryKey);
      if (!shouldPoll(previous) || !focused() || !online()) return previous?.data ?? null;
      const running = active(runAt(previous));
      const pending = pendingKeys(previous?.data?.evidence);
      const keys = running ? new Set([...pollKeys(visit), ...pending]) : new Set(pending);
      const replies = await Promise.all(keyBatches(keys).map(batch => fetchDailyEvidence(batch, signal)));
      const evidence_run = replies.at(-1).evidence_run;
      const evidence = Object.assign({}, client.getQueryData(queryKey)?.evidence, ...replies.map(reply => reply.evidence));
      // A summary-only idle read or the last of several batches can race older key data.
      // Read remaining pending keys once after idle; a stopped run can still leave queued rows.
      const finalized = !running && replies.every(reply => !active(reply.evidence_run))
        && pendingKeys(evidence).every(key => keys.has(key));
      return { evidence_run, evidence, finalized };
    },
    staleTime: query => !active(runAt(query.state)) && needsFinal(query.state) ? 0 : Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchInterval: query => shouldPoll(query.state) ? 3000 : false,
    retry: false,
    gcTime: 30 * 60 * 1000,
  });
  return { factsByKey: query.data?.evidence, run: latestRun(query.data, query.dataUpdatedAt, triage), stale: query.isError };
}
