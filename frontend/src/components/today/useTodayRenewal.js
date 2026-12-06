import { useEffect, useState } from 'react';
import { formatWhen } from '../../utils/stepModelStatus.js';
import { shortlistIds } from './todaySlate.js';

// New shortlist outcome: compare both sets of paper IDs, not their analysis status.
export default function useTodayRenewal(view) {
  const [renewal, setRenewal] = useState(null);
  const [renewResult, setRenewResult] = useState(null);
  const startRenewal = () => {
    setRenewResult(null);
    setRenewal({ visitId: view.visit?.id, ids: shortlistIds(view.visit),
      at: view.visit?.createdAt });
    view.renew();
  };
  useEffect(() => {
    if (!renewal) return;
    if (view.selectionError) { setRenewal(null); return; }
    if (!view.visit || view.visit.invalid || view.visit.id === renewal.visitId) return;
    const added = [...shortlistIds(view.visit)].filter(id => !renewal.ids.has(id)).length;
    const { failed, reason } = view.visit.preparation || {};
    setRenewResult({ added, since: formatWhen(renewal.at), failed, reason });
    setRenewal(null);
  }, [renewal, view.visit, view.selectionError]);
  return { renewResult, startRenewal };
}
