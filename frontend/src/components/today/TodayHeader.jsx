import { Link } from 'react-router-dom';
import Spinner from '../ui/Spinner.jsx';
import Icon from '../ui/Icon.jsx';
import ZoteroSyncLine from './ZoteroSyncLine.jsx';
import TodayMoreMenu from './TodayMoreMenu.jsx';

const number = value => value.toLocaleString();

function TodayFunnel({ funnel, shown }) {
  const { processed_today: seen, kept_today: kept, model_rejected_today: rejected, pool_total: total } = funnel;
  const other = seen - rejected - kept;
  const excluded = total - funnel.quality_excluded - funnel.displayable;
  return <details className="mt-1 text-xs leading-relaxed text-slate-600">
    <summary className="cursor-pointer text-slate-700">Today: {number(seen)} processed · {number(rejected)} filtered by the model · {number(kept)} kept · {number(total)} in the 7-day pool</summary>
    <p className="mt-1">
      Today’s feed rows: {rejected > 0 ? <Link to="/ops?tab=review&state=gate_rejected" className="underline">
        {number(rejected)} filtered by the model ({Math.round(100 * rejected / seen)}%; open Feed review)</Link> : 'none filtered by the model'},
      {' '}{number(kept)} still kept for review{other > 0 && `, ${number(other)} duplicates or other outcomes`}.
      {' '}Of {number(total)} papers in the 7-day pool, {number(funnel.earlier_days)} are from earlier days,
      {' '}{number(funnel.quality_excluded)} hidden by the quality check{excluded > 0 && `, ${number(excluded)} duplicate titles or other review exclusions`};
      {' '}showing {number(shown)}. {funnel.auto_quality_labels > 0 && `${number(funnel.auto_quality_labels)} automatic quality labels exist across all dates, separate from this pool.`}
    </p>
  </details>;
}

function EvidenceProgress({ run, stale }) {
  if (!run) return null;
  if (!run.enabled) return <p className="mt-1 text-xs text-slate-600">Evidence off</p>;
  return <p role="status" className="mt-1 text-xs text-slate-600">
    Evidence: {run.done?.toLocaleString() ?? '—'} of {run.total?.toLocaleString() ?? '—'} checked · {run.unavailable?.toLocaleString() ?? '—'} unavailable
    {stale && ' · last known status'}
  </p>;
}

// Title, sync line, «New shortlist» / «More» buttons and the More row.
export default function TodayHeader({ enabled, view, triage, shown, shortlistSummary, evidenceRun, evidenceError,
  hasVisit, moreOpen, onToggleMore, onRenew }) {
  const showMore = moreOpen || triage.draining || triage.query.isError;
  return <header className="mb-3">
    <h1 className="font-display text-2xl font-light text-slate-900">Today’s reading</h1>
    <p className="mt-0.5 text-xs text-slate-500">
      {shortlistSummary || 'New papers from your feeds — decide what enters your library.'}
    </p>
    {view.visit?.funnel && <TodayFunnel funnel={view.visit.funnel} shown={shown} />}
    {hasVisit && !view.visit.funnel && <p className="mt-1 text-xs text-slate-600">
      This saved shortlist is partial. Choose New shortlist to see the full pool.
    </p>}
    <EvidenceProgress run={evidenceRun} stale={evidenceError} />
    <ZoteroSyncLine enabled={enabled} busy={view.busy} />
    <div className="mt-3 flex items-center gap-2">
      <button type="button" onClick={onRenew} disabled={!view.canRenew} aria-busy={view.renewing}
        className="inline-flex min-h-11 flex-1 items-center justify-center gap-2 rounded-lg bg-forest-800 px-4 text-sm font-medium text-white hover:bg-forest-700 disabled:bg-slate-300 disabled:text-slate-100 sm:flex-none">
        {view.renewing && <Spinner size="xs" color="teal-on-fill" />}
        {view.renewing ? 'Choosing papers…' : 'New shortlist'}
      </button>
      <button type="button" aria-expanded={showMore} aria-controls="today-more" onClick={onToggleMore}
        className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-slate-300 px-3 text-sm text-slate-700 hover:bg-slate-100">
        More<Icon name="chevron" size={14} className={`transition-transform duration-150 ${showMore ? 'rotate-90' : ''}`} />
      </button>
    </div>
    <TodayMoreMenu show={showMore} showRefresh={hasVisit && shown > 0} view={view} triage={triage} />
  </header>;
}
