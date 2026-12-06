// One-line notice when the deep-review model/tier changed in the last days (Today + Settings).
// Reuses StatusBanner (warn = recoverable, not an error); renders nothing when unchanged or unreadable.
import { useQuery } from '@tanstack/react-query';
import { fetchRoutingChange } from '../../api/stepModelsApi.js';
import { StatusBanner } from '../library/shared.jsx';

export default function RoutingChangeNotice() {
  const change = useQuery({ queryKey: ['routing-change'], queryFn: fetchRoutingChange, retry: false });
  return <StatusBanner tone="warn" message={change.data?.notice} />;
}
