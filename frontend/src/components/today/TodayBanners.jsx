import { useEffect, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { switchDeepReview } from '../../api/connectionsApi.js';
import { retryPreparation } from '../../api/dailyApi.js';
import { taskUrl } from '../../utils/settingsNavigation.js';
import { livePreparationText, preparationText } from '../../utils/todayVisit.js';
import { ErrorBanner, StatusBanner } from '../library/shared.jsx';
import RoutingChangeNotice from '../settings/RoutingChangeNotice.jsx';
import Button from '../ui/Button.jsx';

const TRIAGE_STATUS = ['triage-status'];
const FALLBACK_SETTINGS = taskUrl({ pathname: '/settings' }, 'connection');
const modelLabel = ({ model, host }) => host ? `${model} (${host})` : model;
const sameModel = (a, b) => a?.model === b?.model && a?.host === b?.host;

function useReviewRecovery() {
  const client = useQueryClient();
  const [lastSwitch, setLastSwitch] = useState(null);
  const retry = useMutation({ mutationFn: () => retryPreparation(), retry: false, networkMode: 'always',
    onSuccess: () => client.invalidateQueries({ queryKey: TRIAGE_STATUS }) });
  const swap = useMutation({ mutationFn: () => switchDeepReview(), retry: false, networkMode: 'always',
    onSuccess: async receipt => {
      setLastSwitch(receipt);
      retry.reset();
      // Publish the confirmed pair even if the status refresh is slow or fails.
      client.setQueryData(TRIAGE_STATUS, status => status?.preparation ? ({ ...status,
        preparation: { ...status.preparation, provider: { stage: 'deep_review', ...receipt.current, fallback: receipt.fallback } },
      }) : status);
      await Promise.all([TRIAGE_STATUS, ['setup-status'], ['llm-connections'], ['runtime-config'],
        ['llm-reachability'], ['deep-review-reachability']].map(queryKey => client.invalidateQueries({ queryKey })));
    },
  });
  return { lastSwitch, retry, swap };
}

function reviewActionNote({ swap, retry }, running) {
  if (swap.isError) return swap.error.status === 409 ? swap.error.message : 'Could not confirm the switch. Refresh Today before trying again.';
  if (retry.isError) return 'Could not confirm the retry. Check preparation status before trying again.';
  if (running) return 'Analyzing papers…';
  if (retry.data?.started === false) return 'No retry started.';
  return null;
}

function ReviewActions({ recovery, warning, preparation, switched }) {
  const { swap, retry } = recovery;
  const { provider, failed, running } = preparation || {};
  const fallback = provider?.fallback;
  const note = reviewActionNote(recovery, switched && running);
  const disabled = swap.isPending || retry.isPending || (swap.isError && swap.error.status !== 409);
  const canRetry = switched && (!retry.data?.started || failed > 0);
  return <StatusBanner tone={!switched || swap.isError || retry.isError ? 'warn' : 'success'} message={
    <div className="space-y-2 [overflow-wrap:anywhere]">
      <p>{switched ? `Using ${modelLabel(provider)} for deep review.` : warning}</p>
      {fallback && <p>Earlier reviews made with the old model will show as outdated.</p>}
      {note && <p>{note}</p>}
      <div className="flex flex-wrap gap-2">
        {canRetry && <Button className="min-h-11" size="sm" disabled={disabled || running} onClick={() => retry.mutate()}>Retry now</Button>}
        {fallback && <Button className="min-h-11 max-w-full" size="sm" variant={switched ? 'secondary' : 'primary'}
          disabled={disabled} onClick={() => swap.mutate()}>
          {switched ? `Switch back to ${fallback.model}` : `Switch to ${modelLabel(fallback)}`}
        </Button>}
        {fallback === null && !switched && <Link to={FALLBACK_SETTINGS} className="inline-flex min-h-11 items-center underline underline-offset-2">Choose a fallback model</Link>}
      </div>
    </div>
  } />;
}

function PreparationProgress({ progress }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    // Update only this line, without polling again or re-rendering the shortlist.
    const timer = setInterval(() => setNow(Date.now()), 3000);
    return () => clearInterval(timer);
  }, []);
  return <p role="status" className="mb-3 text-xs text-slate-600 [overflow-wrap:anywhere]">{livePreparationText(progress, now)}</p>;
}

function RenewalNote({ result, preparation, llm }) {
  const recovery = useReviewRecovery();
  const warning = result?.added === 0 && result.failed > 0
    ? `No new papers: ${result.failed} could not be analyzed - ${result.reason}` : preparationText(preparation, llm);
  const provider = preparation?.provider;
  const { lastSwitch, swap } = recovery;
  const switched = lastSwitch && sameModel(provider, lastSwitch.current) && sameModel(provider?.fallback, lastSwitch.fallback);
  if (warning || switched || swap.isError) return <ReviewActions {...{ recovery, warning, preparation, switched }} />;
  if (preparation?.running) return <PreparationProgress progress={preparation.progress} />;
  if (!result) return null;
  return <p role="status" className="mb-3 text-xs text-slate-600">{result.added > 0
    ? `New shortlist: ${result.added} new ${result.added === 1 ? 'paper' : 'papers'}`
    : `Same papers — nothing new${result.since ? ` since ${result.since}` : ''}`}</p>;
}

export function ErrorBanners({ view, triage }) {
  const { status } = triage;
  const lastRunError = !triage.unknown && !triage.running && (status?.error || status?.rescore_error);
  return <>
    <ErrorBanner error={view.selectionError} title="Selection failed — existing shortlist kept" />
    <ErrorBanner error={view.statusError} title="Member status unavailable — shortlist kept" />
    <ErrorBanner error={view.actionError} title="Action response unavailable — check each paper" />
    <ErrorBanner error={triage.mutation.error} title="Triage backlog unavailable" />
    <ErrorBanner error={triage.query.error} title="Triage status unavailable — reconnecting" />
    {lastRunError && <ErrorBanner error={status.error || status.rescore_error} title="Last triage run failed" />}
  </>;
}

export function StatusBanners({ view, preparation, llm, renewal }) {
  return <>
    <RoutingChangeNotice />
    <RenewalNote result={view.renewing ? null : renewal} preparation={preparation} llm={llm} />
    {view.persistenceFailed && <StatusBanner tone="warn" message="Browser storage is unavailable. This shortlist stays open here but may not survive reload. The shortlist itself never resends actions." />}
    {view.visit?.invalid && <StatusBanner tone="warn" message="The saved shortlist could not be read. New shortlist explicitly replaces it; no saved action is replayed." />}
    {view.inFlightCount > 0 && <StatusBanner tone="warn" message={`${view.inFlightCount} ${view.inFlightCount === 1 ? 'paper is' : 'papers are'} still being added. New shortlist is available once they finish.`} />}
    {view.parkedCount > 0 && <StatusBanner tone="warn" message={<>
      {`${view.parkedCount} ${view.parkedCount === 1 ? 'paper waits' : 'papers wait'} for Zotero. Close Zotero, then apply them in Ops › Feed review.`}
      {' '}<Link to="/ops?tab=review" className="inline-flex min-h-11 items-center underline underline-offset-2">Apply approved → Zotero</Link>
    </>} />}
  </>;
}
