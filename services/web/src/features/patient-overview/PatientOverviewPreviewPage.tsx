import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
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
import { MAX_PATIENTS, useSavedSelection } from './savedSelection';
import { useOverlayInUrl } from './useOverlayInUrl';

const STATES: { value: InventedState; label: string }[] = [
  { value: 'normal', label: 'Normal' },
  { value: 'loading', label: 'Loading' },
  { value: 'lost', label: 'Connection lost after 30 seconds' },
  { value: 'gone', label: 'Two cases no longer available' },
];

const COUNTS = [0, 1, 6, 12, 20, 32, 64];

/** The patient overview with invented patients, without login. Development only. */
export function PatientOverviewPreviewPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [selected, setSelected] = useSavedSelection('dev-preview');
  const { open, openOverlay, closeOverlay } = useOverlayInUrl();

  const state = STATES.find(({ value }) => value === searchParams.get('state'))?.value ?? 'normal';

  const choose = (count: number) =>
    setSelected(INVENTED_CASES.slice(0, count).map(({ caseId }) => caseId));

  return (
    <>
      <PageHeader
        label="Development"
        title="Patient overview preview"
        description="All patients and values on this page are invented."
      />
      <section className="surface-card space-y-5 p-4 md:p-5">
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="preview-count" className="mr-2 font-medium">
            Patients
          </label>
          <input
            id="preview-count"
            type="number"
            min={0}
            max={MAX_PATIENTS}
            value={selected.length}
            onChange={(event) => choose(event.target.valueAsNumber || 0)}
            className="field-input w-20"
          />
          {COUNTS.map((count) => (
            <Button key={count} size="sm" variant="outline" onClick={() => choose(count)}>
              {count}
            </Button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="preview-state" className="mr-2 font-medium">
            State
          </label>
          <select
            id="preview-state"
            value={state}
            onChange={(event) => setSearchParams({ state: event.target.value }, { replace: true })}
            className="field-input"
          >
            {STATES.map(({ value, label }) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <Button onClick={openOverlay}>
          <LayoutGrid aria-hidden />
          Patient overview
        </Button>
      </section>
      {open ? (
        <InventedOverlay
          key={state}
          state={state}
          selected={selected}
          onSelectedChange={setSelected}
          onClose={closeOverlay}
        />
      ) : null}
    </>
  );
}

type InventedOverlayProps = {
  state: InventedState;
  selected: string[];
  onSelectedChange: (caseIds: string[]) => void;
  onClose: () => void;
};

function InventedOverlay({ state, ...props }: InventedOverlayProps) {
  const [fetchNewest] = useState(() => createInventedFetch(state));
  const [cases] = useState(() =>
    INVENTED_CASES.filter(({ caseId }) => state !== 'gone' || caseId !== GONE_CASES.inList),
  );
  return <PatientOverviewOverlay cases={cases} fetchNewest={fetchNewest} {...props} />;
}
