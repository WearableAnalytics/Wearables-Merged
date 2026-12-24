import { useEffect, useEffectEvent, useState } from 'react';
import { LayoutGrid } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { fetchCases, fetchNewestValues, isPatientOverviewEnabled } from './api';
import { PatientOverviewOverlay } from './PatientOverviewOverlay';
import { useSavedSelection } from './savedSelection';
import type { OverviewCase } from './types';
import { useOverlayInUrl } from './useOverlayInUrl';

type PatientOverviewButtonProps = {
  userId: string;
  /** All registered cases, or null while they load. */
  cases: OverviewCase[] | null;
  /** Called with a new list each time the settings open. */
  onCasesChange: (cases: OverviewCase[]) => void;
};

/** Opens the patient overview. Shows nothing while the server has it switched off. */
export function PatientOverviewButton({ userId, cases, onCasesChange }: PatientOverviewButtonProps) {
  const [enabled, setEnabled] = useState(false);
  const [selected, setSelected] = useSavedSelection(userId);
  const { view, openOverlay, changeView, closeOverlay } = useOverlayInUrl();

  useEffect(() => {
    let cancelled = false;
    void isPatientOverviewEnabled().then((answer) => {
      if (!cancelled) setEnabled(answer);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const inSettings = enabled && view === 'settings';
  const showNewCases = useEffectEvent(onCasesChange);
  useEffect(() => {
    if (!inSettings) return;
    let cancelled = false;
    fetchCases()
      .then((newCases) => {
        if (!cancelled) showNewCases(newCases);
      })
      .catch(() => {}); // the list from before stays
    return () => {
      cancelled = true;
    };
  }, [inSettings]);

  if (!enabled) return null;
  return (
    <>
      <Button variant="outline" className="shrink-0" onClick={openOverlay}>
        <LayoutGrid aria-hidden />
        Patient overview
      </Button>
      {view ? (
        <PatientOverviewOverlay
          cases={cases}
          selected={selected}
          onSelectedChange={setSelected}
          fetchNewest={fetchNewestValues}
          view={view}
          onViewChange={changeView}
          onClose={closeOverlay}
        />
      ) : null}
    </>
  );
}
