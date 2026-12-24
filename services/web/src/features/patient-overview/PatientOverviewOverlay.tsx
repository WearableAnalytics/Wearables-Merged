import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Users, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ChoosePatientsPanel } from './ChoosePatientsPanel';
import { PatientTile } from './PatientTile';
import { getTileLayout, TILE_GAP } from './tileLayout';
import type { FetchNewestValues, OverviewCase } from './types';
import { useElementSize } from './useElementSize';
import { useNewestValues } from './useNewestValues';
import { useNow } from './useNow';

const formatTime = (value: string | number, withSeconds: boolean) =>
  new Date(value).toLocaleTimeString('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    ...(withSeconds ? { second: '2-digit' } : {}),
  });

type PatientOverviewOverlayProps = {
  /** All registered cases, or null while they load. */
  cases: OverviewCase[] | null;
  selected: string[];
  onSelectedChange: (caseIds: string[]) => void;
  /** Must stay the same function between renders. */
  fetchNewest: FetchNewestValues;
  onClose: () => void;
};

/** Newest vitals of the chosen patients, one tile each. Render it only while it is open. */
export function PatientOverviewOverlay({
  cases,
  selected,
  onSelectedChange,
  fetchNewest,
  onClose,
}: PatientOverviewOverlayProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const chooseButtonRef = useRef<HTMLButtonElement>(null);
  const [panelOpen, setPanelOpen] = useState(selected.length === 0);
  const { setElement: setTileArea, width, height } = useElementSize();
  const { byCase, updatedAt, connectionLostSince } = useNewestValues(selected, fetchNewest);
  const now = useNow();

  const openedFrom = useRef<Element | null>(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) {
      openedFrom.current = document.activeElement;
      dialog.showModal();
      // showModal() puts the focus on the first button. With an open panel, the search is more useful.
      dialog.querySelector<HTMLInputElement>('input[type="search"]')?.focus();
    }
    return () => {
      if (openedFrom.current instanceof HTMLElement) openedFrom.current.focus();
    };
  }, []);

  useEffect(() => {
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = overflow;
    };
  }, []);

  const closePanel = () => {
    setPanelOpen(false);
    chooseButtonRef.current?.focus();
  };

  const removeTile = (caseId: string) => {
    onSelectedChange(selected.filter((id) => id !== caseId));
    if (selected.length === 1) setPanelOpen(true);
    else chooseButtonRef.current?.focus();
  };

  const caseById = useMemo(() => new Map(cases?.map((item) => [item.caseId, item])), [cases]);
  const tilesPerPatient = new Map<string, number>();
  for (const caseId of selected) {
    const patientId = caseById.get(caseId)?.patientId;
    if (patientId) tilesPerPatient.set(patientId, (tilesPerPatient.get(patientId) ?? 0) + 1);
  }

  const layout = getTileLayout(selected.length, width, height);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="patient-overview-title"
      className="m-auto h-[calc(100dvh-1rem)] max-h-none w-[calc(100vw-1rem)] max-w-none overflow-hidden rounded-2xl border border-border bg-background p-0 text-foreground shadow-[var(--shadow-modal)] backdrop:bg-black/60 md:h-[calc(100dvh-2rem)] md:w-[calc(100vw-2rem)]"
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        if (event.target instanceof Element && event.target.closest('aside')) closePanel();
        else onClose();
      }}
      // Closed by the browser itself, such as with the back gesture on a phone
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClose={onClose}
    >
      <div className="relative flex h-full">
        <div className="flex min-w-0 flex-1 flex-col gap-3 p-3 md:p-4">
          <header className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <div className="mr-auto min-w-0">
              <h2 id="patient-overview-title" className="text-section-title">
                Patient overview
              </h2>
              <p className="m-0 text-sm text-muted-foreground">
                Newest values received. Not live monitoring.
              </p>
            </div>
            {updatedAt ? (
              <span className="text-sm tabular-nums text-muted-foreground">
                Updated {formatTime(updatedAt, true)}
              </span>
            ) : null}
            <Button
              ref={chooseButtonRef}
              variant="outline"
              aria-expanded={panelOpen}
              onClick={() => (panelOpen ? closePanel() : setPanelOpen(true))}
            >
              <Users aria-hidden />
              Choose patients
            </Button>
            <Button
              size="icon"
              variant="ghost"
              aria-label="Close patient overview"
              className="max-md:absolute max-md:right-2 max-md:top-2"
              onClick={onClose}
            >
              <X aria-hidden />
            </Button>
          </header>

          <div role="status" className="empty:-mt-3">
            {connectionLostSince !== null && selected.length > 0 ? (
              <p className="m-0 flex items-center gap-2 rounded-xl border border-[hsl(var(--warning)/0.5)] bg-[hsl(var(--warning)/0.16)] px-3 py-2 font-medium">
                <AlertTriangle aria-hidden className="h-4 w-4 shrink-0" />
                Connection lost since {formatTime(connectionLostSince, false)}
              </p>
            ) : null}
          </div>

          <div
            ref={setTileArea}
            // The padding leaves room for the focus ring of the outer tiles
            className="-m-0.5 min-h-0 flex-1 overflow-y-auto overscroll-contain p-0.5 [scrollbar-gutter:stable]"
          >
            {selected.length === 0 ? (
              <p className="m-0 text-muted-foreground">
                No patients chosen yet. Tick a patient in “Choose patients”.
              </p>
            ) : width === 0 ? null : (
              <ul
                className="m-0 grid list-none p-0"
                style={{
                  gap: TILE_GAP,
                  gridTemplateColumns: `repeat(${layout.columns}, ${layout.tileWidth}px)`,
                  // Grows rather than cutting off a value, for example with a large browser font
                  gridAutoRows: `minmax(${layout.tileHeight}px, auto)`,
                }}
              >
                {selected.map((caseId) => {
                  const overviewCase = caseById.get(caseId);
                  return (
                    <li key={caseId} className="min-w-0">
                      <PatientTile
                        caseId={caseId}
                        overviewCase={overviewCase}
                        casesLoading={cases === null}
                        newest={byCase.get(caseId)}
                        size={layout.size}
                        now={now}
                        showCaseId={(tilesPerPatient.get(overviewCase?.patientId ?? '') ?? 0) > 1}
                        onRemove={() => removeTile(caseId)}
                      />
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>

        {panelOpen ? (
          <ChoosePatientsPanel
            className="w-[22rem] shrink-0 border-l border-border max-md:absolute max-md:inset-0 max-md:z-20 max-md:w-full"
            cases={cases}
            selected={selected}
            onChange={onSelectedChange}
            onClose={closePanel}
          />
        ) : null}
      </div>
    </dialog>
  );
}
