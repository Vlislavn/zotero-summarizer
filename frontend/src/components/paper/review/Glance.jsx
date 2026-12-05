import { useState } from 'react';
import { BAND_LABEL, gradeBasis, letterMuted, mutedReason } from './tones.js';
import { rubricLabel } from './briefModel.js';
import { metricView } from './metricModel.js';
import { rigorDisplay } from './ReviewCoverage.jsx';

// The paper at a glance, inside the verdict card: how well it is supported (grade,
// checks met, flags), the numbers it reports, and its strength next to its weakness.
// Every value is a stored review field shown as stored; nothing here is computed
// beyond counting cells and locating the number inside a reported metric.

const EYEBROW = 'text-[11px] font-medium uppercase tracking-[0.08em] text-slate-500';
const GRADE_INK = { A: 'text-forest-800', B: 'text-sky-700', C: 'text-amber-800', D: 'text-rose-700' };
const MUTED_INK = 'text-slate-500';
const LEGEND_ID = 'quality-letter-legend';
const LETTER_LEGEND = "Letter = share of this paper type's checks met with a quote. Green = also no critical gap and no "
  + 'automatic warning. Unassessed items do not count as misses; an item can be out of scope or the review may not have read enough to judge it.';

// The one-line legend behind the «?» next to the Rigor label.
function LegendButton({ open, onToggle }) {
  return (
    <button
      type="button" onClick={onToggle} aria-expanded={open} aria-controls={LEGEND_ID} aria-label="What does the rigor letter mean?"
      className="no-tap-min relative inline-flex h-5 w-5 items-center justify-center rounded-full border border-slate-300 text-[11px] font-medium normal-case tracking-normal text-slate-600 after:absolute after:-inset-3 after:content-[''] hover:bg-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-forest-700"
    >?</button>
  );
}

// One cell per applicable check: met = Forest, not met = clay.
function ChecksBar({ met, applicable }) {
  return (
    <div role="img" aria-label={`${met} of ${applicable} checks met`} className="flex h-2 max-w-[14rem] gap-0.5">
      {Array.from({ length: applicable }, (_, i) => (
        <span key={i} className={`h-full flex-1 rounded-full ${i < met ? 'bg-forest-700' : 'bg-rose-300'}`} />
      ))}
    </div>
  );
}

function QualityTile({ rigor, band, quality, redFlags }) {
  const { grade, text } = rigor;
  const [legend, setLegend] = useState(false);
  const met = Number(quality?.coverage_met) || 0;
  const applicable = Number(quality?.coverage_applicable) || 0;
  const basis = gradeBasis(quality?.coverage_met, quality?.coverage_applicable);
  const facts = [BAND_LABEL[band], quality?.type_uncertain ? 'type uncertain' : ''].filter(Boolean).join(' · ');
  // Rule D: a green A needs band = highlight; otherwise it is grey and says why (one reason).
  const gaps = (quality?.missing_critical || []).map((k) => String(k || '').trim()).filter(Boolean).map(rubricLabel);
  const muted = letterMuted(grade, band);
  const note = muted ? `checklist only — ${mutedReason(band, gaps)}` : grade === 'A' ? 'no critical gap found' : '';
  const flagged = band === 'flag';
  const plural = redFlags.length === 1 ? '' : 's';
  return (
    <div className="min-w-0">
      <div className={`${EYEBROW} flex items-center gap-2`}>
        Rigor
        {grade && <LegendButton open={legend} onToggle={() => setLegend((v) => !v)} />}
      </div>
      <div className="mt-1 flex items-center gap-3" data-feedback-field="quality">
        {grade && <span title="Saved rigor grade" className={`font-display text-[40px] font-light leading-none ${muted ? MUTED_INK : GRADE_INK[grade] || 'text-slate-700'}`}>{grade}</span>}
        <div className="min-w-0 flex-1 space-y-1.5 text-[13px] leading-snug text-slate-700">
          {text && <div>{text}</div>}
          {(basis || facts) && <div>{[basis, facts].filter(Boolean).join(' · ')}</div>}
          {basis && <ChecksBar met={met} applicable={applicable} />}
          {note && <div className={muted ? 'text-slate-600' : 'text-forest-800'}>{note}</div>}
        </div>
      </div>
      {legend && <p id={LEGEND_ID} className="mt-2 max-w-[66ch] text-[12px] leading-snug text-slate-600">{LETTER_LEGEND}</p>}
      {redFlags.length > 0 && (
        <div data-feedback-field="red_flags" className={`mt-2 text-[13px] leading-snug ${flagged ? 'text-rose-700' : 'text-slate-600'}`} title={redFlags.slice(0, 3).join('; ')}>
          {flagged ? `⚠ ${redFlags.length} red flag${plural} to verify` : `Notes to verify (${redFlags.length})`}
        </div>
      )}
    </div>
  );
}

const TRACK = 'relative block h-1.5 overflow-hidden rounded-full bg-slate-200';
const FILL = 'absolute inset-y-0 rounded-full bg-forest-700';

function MetricVisual({ visual }) {
  if (!visual) return null;
  if (visual.kind === 'pair') {
    return (
      <span aria-hidden="true" className="mt-1.5 block max-w-[14rem] space-y-1">
        {visual.fills.map((fill, i) => (
          <span key={i} className={TRACK}><span className={`${FILL} left-0 ${i ? 'opacity-45' : ''}`} style={{ width: `${fill * 100}%` }} /></span>
        ))}
      </span>
    );
  }
  const from = visual.kind === 'range' ? visual.from : 0;
  const to = visual.kind === 'range' ? visual.to : visual.fill;
  return (
    <span aria-hidden="true" className={`${TRACK} mt-1.5 max-w-[14rem]`}>
      <span className={FILL} style={{ left: `${from * 100}%`, width: `${(to - from) * 100}%` }} />
    </span>
  );
}

// The first metric leads with its number set large; the reported string stays whole under it.
function MetricsTile({ metrics }) {
  const [hero, ...rest] = metrics.map((text) => ({ text, ...metricView(text) }));
  return (
    <div className="min-w-0" data-feedback-field="metrics">
      <div className={EYEBROW}>{metrics.length > 1 ? 'Metrics' : 'Key metric'} · as reported</div>
      <div className="mt-1">
        {hero.lead && <div className="font-display text-[30px] font-light leading-tight tabular-nums text-forest-800">{hero.lead}</div>}
        <div className="text-[13px] leading-snug text-slate-700">{hero.text}</div>
        <MetricVisual visual={hero.visual} />
      </div>
      {rest.length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {rest.map((m, i) => (
            <li key={i} className="!text-[13px] !leading-snug text-slate-700">
              {m.before}<span className="font-medium tabular-nums text-forest-800">{m.lead}</span>{m.after}
              <MetricVisual visual={m.visual} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ProsCons({ strength, weakness }) {
  const row = (mark, label, text, ink) => text && (
    <div className="grid grid-cols-[1.25rem_minmax(0,1fr)] items-baseline">
      <span aria-hidden="true" className={`font-medium ${ink}`}>{mark}</span>
      <div className="text-[14px] leading-snug text-slate-800"><span className="sr-only">{label}: </span>{text}</div>
    </div>
  );
  return (
    <div className="space-y-1.5" data-feedback-field="strength_weakness">
      {row('+', 'Strength', strength, 'text-forest-700')}
      {row('−', 'Weakness', weakness, 'text-rose-700')}
    </div>
  );
}

/**
 * `strength` / `weakness` are ready nodes (the caller owns the "could not be grounded" state).
 * Renders nothing when the review has none of the three parts.
 */
export default function Glance({ digest, quality, grade, band, redFlags, isNonPaper, strength, weakness }) {
  const metrics = (digest?.parameters?.metrics || []).map((x) => String(x || '').trim()).filter(Boolean);
  const rigor = rigorDisplay(grade, quality);
  const showQuality = !isNonPaper && Boolean(rigor.text || BAND_LABEL[band] || redFlags.length
    || gradeBasis(quality?.coverage_met, quality?.coverage_applicable));
  if (!showQuality && !metrics.length && !strength && !weakness) return null;
  return (
    <div role="group" aria-label="At a glance" className="mt-3 space-y-3 border-t border-slate-200/70 pt-3">
      {(showQuality || metrics.length > 0) && (
        <div className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
          {showQuality && <QualityTile rigor={rigor} band={band} quality={quality} redFlags={redFlags} />}
          {metrics.length > 0 && <MetricsTile metrics={metrics} />}
        </div>
      )}
      {(strength || weakness) && <ProsCons strength={strength} weakness={weakness} />}
    </div>
  );
}
