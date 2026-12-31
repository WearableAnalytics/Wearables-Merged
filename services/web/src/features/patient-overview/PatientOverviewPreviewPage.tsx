import { useMemo } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import { LayoutGrid } from 'lucide-react';
import { PageHeader } from '@/components/custom/PageHeader';
import { Button } from '@/components/ui/button';
import {
  createInventedFetch,
  GONE_CASES,
  INVENTED_CASES,
  type InventedState,
} from './inventedPatients';
import { PatientOverviewOverlay } from './PatientOverviewOverlay';
import { useSavedSelection } from './savedSelection';
import { useOverlayInUrl } from './useOverlayInUrl';

const STATES: { value: InventedState; label: string }[] = [
  { value: 'normal', label: 'Normal' },
  { value: 'loading', label: 'Loading' },
  { value: 'lost', label: 'Connection lost after one minute' },
  { value: 'gone', label: 'Two cases no longer available' },
];

const COUNTS = [0, 1, 6, 12, 20, 32, 64];

/** The patient overview with invented patients, without login. Development only. */
export function PatientOverviewPreviewPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { state: historyState } = useLocation();
  const [selected, setSelected] = useSavedSelection('dev-preview');
  const { view, openOverlay, changeView, closeOverlay } = useOverlayInUrl();

  const state = STATES.find(({ value }) => value === searchParams.get('state'))?.value ?? 'normal';
  const fetchNewest = useMemo(() => createInventedFetch(state), [state]);
  const cases = useMemo(
    () => INVENTED_CASES.filter(({ caseId }) => state !== 'gone' || caseId !== GONE_CASES.inList),
    [state],
  );

  const changeState = (value: string) =>
    setSearchParams(
      (params) => {
        params.set('state', value);
        return params;
      },
      { replace: true, state: historyState },
    );

  const previewSettings = (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-xl border border-dashed border-border px-3 py-2 text-sm">
      <span className="font-medium">Only in this preview</span>
      <div role="group" aria-label="Number of patients" className="flex flex-wrap items-center gap-1">
        <span className="mr-1">Patients</span>
        {COUNTS.map((count) => (
          <Button
            key={count}
            size="sm"
            variant="outline"
            className="h-8"
            onClick={() => setSelected(INVENTED_CASES.slice(0, count).map(({ caseId }) => caseId))}
          >
            {count}
          </Button>
        ))}
      </div>
      <label className="flex items-center gap-2">
        State
        <select
          value={state}
          onChange={(event) => changeState(event.target.value)}
          className="field-input"
        >
          {STATES.map(({ value, label }) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
    </div>
  );

  return (
    <>
      <PageHeader
        label="Development"
        title="Patient overview preview"
        description="All patients and values are invented."
      />
      <Button onClick={openOverlay}>
        <LayoutGrid aria-hidden />
        Patient overview
      </Button>
      {view ? (
        <PatientOverviewOverlay
          cases={cases}
          selected={selected}
          onSelectedChange={setSelected}
          fetchNewest={fetchNewest}
          view={view}
          onViewChange={changeView}
          onClose={closeOverlay}
          moreSettings={previewSettings}
        />
      ) : null}
    </>
  );
}
