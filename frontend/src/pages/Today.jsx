// One retained shortlist; current facts refresh without selecting replacements.
import { useEffect, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import ConfigTask from '../components/settings/ConfigTask.jsx';
import { RssSourcesTask } from '../components/settings/SourceTasks.jsx';
import { taskUrl } from '../utils/settingsNavigation.js';
import NotConfiguredCard from '../components/setup/NotConfiguredCard.jsx';
import { useSetupStatus } from '../hooks/useSetupStatus.js';
import UndoToast from '../components/library/UndoToast.jsx';
import useTodayVisit from '../hooks/useTodayVisit.js';
import useTodayDecisionToast from '../hooks/useTodayDecisionToast.js';
import { preparationProgressText, VISIT_LIMIT } from '../utils/todayVisit.js';
import useTodaySlate from '../components/today/useTodaySlate.js';
import useTodayEvidence from '../components/today/useTodayEvidence.js';
import useTodayRenewal from '../components/today/useTodayRenewal.js';
import useTriageBacklog from '../components/today/useTriageBacklog.js';
import { pickMembers, reviewPreparation } from '../components/today/todaySlate.js';
import TodayHeader from '../components/today/TodayHeader.jsx';
import { ErrorBanners, StatusBanners } from '../components/today/TodayBanners.jsx';
import TodayPlaceholders from '../components/today/TodayPlaceholders.jsx';
import SlateToolbar from '../components/today/SlateToolbar.jsx';
import BulkBar from '../components/today/BulkBar.jsx';
import TodayCardList from '../components/today/TodayCardList.jsx';
import GateAudit from '../components/today/GateAudit.jsx';

function ShowMore({ count, onClick }) {
  return <button type="button" onClick={onClick}
    className="my-3 min-h-11 rounded-lg border border-slate-300 px-4 text-sm text-forest-800 hover:bg-slate-100">
    Show {Math.min(VISIT_LIMIT, count)} more
  </button>;
}

function TodayTask({ task, location }) {
  if (task === 'selection') return <ConfigTask key={task} task={task} backTo={taskUrl(location, null)} backLabel="Back to Today" />;
  if (task === 'rss') return <RssSourcesTask key={task} />;
  return <section role="alert"><h1>Today task not found</h1><Link to={taskUrl(location, null)}>Back to Today</Link></section>;
}

export default function Today() {
  const location = useLocation();
  const [params] = useSearchParams();
  const task = params.get('task');
  const { status, isPending: statusPending, fetchStatus: statusFetch } = useSetupStatus();
  const enabled = Boolean(status) && !task;
  // Only the first status attempt of the page load counts (isPending is false after an error, so the 5 s retry
  // never re-enters the skeleton); an offline browser shows the stored cards at once.
  const view = useTodayVisit(enabled, statusPending && statusFetch === 'fetching' && navigator.onLine !== false);
  const { selectedIds, setSelected } = view;
  const [addCollectionKey, setAddCollectionKey] = useState('');
  const [feedFilter, setFeedFilter] = useState('');
  const [moreOpen, setMoreOpen] = useState(Boolean(location.state?.focusTask));
  useEffect(() => {
    if (!task && location.state?.focusTask) document.getElementById(`task-${location.state.focusTask}`)?.focus();
  }, [task, location.state?.focusTask]);

  const flow = useTodayDecisionToast({ decide: view.decide, undo: view.undoDecision, busy: view.busy });
  const { members, older, moreRecent, moreOlder, listRef, decideCard, feedNames, hasVisit, caughtUp, empty } = useTodaySlate(view, flow);
  const picked = pickMembers(members, feedFilter, selectedIds);
  const { funnel, archive } = view.visit || {};
  const shortlistSummary = funnel && !view.checking
    ? `Showing ${picked.visible.filter(member => member.paper.pool_position).length.toLocaleString()} of ${funnel.pool_total.toLocaleString()} in your pool${feedFilter ? ' · source filter on' : ''}` : null;
  const commit = kind => {
    view.act(kind, picked.selected.map(member => member.paper.item_id), addCollectionKey);
    setSelected(new Set());
  };
  const llmEnabled = status?.llm?.enabled !== false;
  const { renewResult, startRenewal } = useTodayRenewal(view);
  const watchingReviews = [...picked.visible, ...older].some(({ paper }) => paper.role === 'unreviewed');
  const triage = useTriageBacklog(enabled, view.refresh, watchingReviews);
  const evidence = useTodayEvidence(enabled, view.visit, triage.query);
  const preparation = triage.status?.preparation;
  const reviewStatus = reviewPreparation(view.visit, triage.query);
  const preparing = preparation?.running ? null : preparationProgressText(view.visit?.preparation);

  if (task) return <TodayTask task={task} location={location} />;

  // One readable column (≤ 760 px): the cards are a one-at-a-time cull queue, so a
  // single column keeps the server's order; wider text lines only hurt reading.
  return <section className="mx-auto w-full max-w-[760px] px-1 sm:px-0">
    <NotConfiguredCard />
    <TodayHeader enabled={enabled} view={view} triage={triage} shown={picked.visible.length} hasVisit={hasVisit}
      shortlistSummary={shortlistSummary} evidenceRun={evidence.run} evidenceError={evidence.stale}
      moreOpen={moreOpen} onToggleMore={() => setMoreOpen(!moreOpen)} onRenew={startRenewal} />
    <StatusBanners view={view} preparation={preparation} llm={status?.llm} renewal={renewResult} />
    <ErrorBanners view={view} triage={triage} />
    <TodayPlaceholders loading={view.loading} hasVisit={hasVisit} empty={empty}
      caughtUp={caughtUp} preparing={preparing} />
    {members.length > 0 && <>
      <SlateToolbar members={members} picked={picked} feedNames={feedNames} feedFilter={feedFilter}
        onFeedFilter={setFeedFilter} busy={view.busy} onSelect={setSelected} />
      {picked.selected.length > 0 && <BulkBar picked={picked} collectionKey={addCollectionKey}
        onCollection={setAddCollectionKey} busy={view.busy} llmEnabled={llmEnabled} onCommit={commit}
        onClear={() => setSelected(new Set())} />}
      <TodayCardList visible={picked.visible} view={view} listRef={listRef} decideCard={decideCard}
        llmEnabled={llmEnabled} evidence={evidence.factsByKey} preparation={reviewStatus} reviewFailures={preparation?.review_failures}
        onShowAll={() => setFeedFilter('')} />
      {preparing && <p role="status" className="mt-3 text-xs text-slate-600">{preparing}</p>}
    </>}
    {moreRecent > 0 && !view.checking && <ShowMore count={moreRecent} onClick={() => view.reveal(false)} />}
    {funnel?.older > 0 && !view.checking && <section className="mt-4 text-sm text-slate-600" aria-label="Older papers">
      <p>{funnel.older.toLocaleString()} unhandled papers are older than this 7-day pool.</p>
      {!archive && <button type="button" className="min-h-11 underline text-forest-800" disabled={view.archivePending || !enabled}
        onClick={view.loadArchive}>{view.archivePending ? 'Loading older papers…' : 'Browse older papers'}</button>}
      {view.archiveError && !archive && <p role="alert">Couldn’t load older papers. Try again.</p>}
      {archive && <>
        <p className="my-2">Showing {older.length.toLocaleString()} of {archive.funnel.pool_total.toLocaleString()} older papers.
          {archive.funnel.displayable < archive.funnel.pool_total && ' Duplicate titles and review exclusions are not shown.'}</p>
        {older.length > 0 && <TodayCardList visible={older} label="Older papers" view={view} decideCard={decideCard}
          llmEnabled={llmEnabled} evidence={evidence.factsByKey} preparation={reviewStatus} reviewFailures={preparation?.review_failures} />}
        {moreOlder > 0 && <ShowMore count={moreOlder} onClick={() => view.reveal(true)} />}
      </>}
    </section>}
    {enabled && <GateAudit />}
    {flow.toast && <div className="sticky bottom-2 z-20 mt-3">
      <UndoToast toast={flow.toast} chips={flow.chips} onUndo={flow.undo} onReason={flow.toggleReason} onDismiss={flow.dismiss} />
    </div>}
  </section>;
}
