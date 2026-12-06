// A rubric character budget is not measured coverage of a paper.
export function ReadCoverage({ window, quality, basis }) {
  const { body, cap } = window || {};
  const fraction = quality?.read_fraction;
  const cut = Number.isFinite(cap) && Number.isFinite(body) && body > cap && cap >= 0;
  const abstract = ['abstract', 'abstract_only'].includes(basis) || quality?.basis === 'abstract_only';
  const partialRubric = Number.isFinite(fraction) && fraction >= 0 && fraction < 1;
  const text = abstract ? 'Abstract only'
    : cut || partialRubric ? 'Rigor check used a partial text selection' : null;
  return text ? <p className="mt-1 !text-[13px] !leading-snug text-amber-800">{text}</p> : null;
}

// Trust the effective grade supplied by the backend; counts give context, not a second gate.
export function rigorDisplay(grade, quality) {
  const n = quality?.coverage_applicable;
  const rubric = quality?.rubric;
  const total = quality?.assessed_total ?? (rubric && Object.keys(rubric).length);
  const counts = Number.isInteger(n) && Number.isInteger(total) && total > 0 && n >= 0 && n <= total;
  if (!['A', 'B', 'C', 'D'].includes(grade)) {
    return counts && n < total ? { text: `Not graded · only ${n} of ${total} items could be assessed` } : {};
  }
  return { grade, text: counts ? `graded on ${n} of ${total} checklist items` : 'Checklist count not recorded' };
}
