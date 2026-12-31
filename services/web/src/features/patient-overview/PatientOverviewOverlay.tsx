import { useEffect, useMemo, useRef, type ReactNode } from 'react';
import { AlertTriangle, LayoutGrid, RefreshCw, SlidersHorizontal, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { OverviewSettings } from './OverviewSettings';
import { PatientTile } from './PatientTile';
import { getTileLayout, TILE_GAP } from './tileLayout';
import type { FetchNewestValues, OverviewCase } from './types';
import { useAutoUpdate } from './useAutoUpdate';
import { useElementSize } from './useElementSize';
import { useNewestValues } from './useNewestValues';
import { useNow } from './useNow';
import type { OverviewView } from './useOverlayInUrl';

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
  view: OverviewView;
  onViewChange: (view: OverviewView) => void;
  onClose: () => void;
  /** Shown above the settings. */
  moreSettings?: ReactNode;
};

const NOBODY: string[] = [];

/**
 * First the settings, then the newest vitals of the chosen patients, one tile each.
 * Render it only while it is open.
 */
export function PatientOverviewOverlay({
  cases,
  selected,
  onSelectedChange,
  fetchNewest,
  view,
  onViewChange,
  onClose,
  moreSettings,
}: PatientOverviewOverlayProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const settingsButtonRef = useRef<HTMLButtonElement>(null);
  const showButtonRef = useRef<HTMLButtonElement>(null);
  const nobody = selected.length === 0;
  const inSettings = view === 'settings' || nobody;
  const { setElement: setTileArea, width, height } = useElementSize();
  const [autoUpdate, setAutoUpdate] = useAutoUpdate();
  const { byCase, updatedAt, connectionLostSince, refresh } = useNewestValues(
    inSettings ? NOBODY : selected,
    fetchNewest,
    autoUpdate,
  );
  const now = useNow();

  const openedFrom = useRef<Element | null>(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) {
      openedFrom.current = document.activeElement;
      dialog.showModal();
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

  // Without patients there are no tiles, for example after the last one was removed
  useEffect(() => {
    if (view === 'tiles' && nobody) onViewChange('settings');
  }, [view, nobody, onViewChange]);

  // With a saved selection, Enter is enough to go on
  const seenTiles = useRef(false);
  useEffect(() => {
    if (!inSettings) {
      seenTiles.current = true;
      settingsButtonRef.current?.focus();
    } else if (showButtonRef.current && !showButtonRef.current.disabled) {
      showButtonRef.current.focus();
    } else {
      dialogRef.current?.querySelector<HTMLInputElement>('input[type="search"]')?.focus();
    }
  }, [inSettings]);

  const removeTile = (caseId: string) => {
    onSelectedChange(selected.filter((id) => id !== caseId));
    settingsButtonRef.current?.focus();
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
        // From the settings back to the tiles, if they were already shown
        if (inSettings && seenTiles.current && !nobody) onViewChange('tiles');
        else onClose();
      }}
      // Closed by the browser itself, such as with the back gesture on a phone
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClose={onClose}
    >
      <div className="relative flex h-full flex-col gap-3 p-3 md:p-4">
        <header className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <div className="mr-auto min-w-0">
            <h2 id="patient-overview-title" className="text-section-title">
              Patient overview
            </h2>
            <p className="m-0 text-sm text-muted-foreground">
              {inSettings
                ? 'Settings: choose who is shown, then open the view.'
                : 'Newest values received. Not live monitoring.'}
            </p>
          </div>
          {updatedAt && !inSettings ? (
            <span className="text-sm tabular-nums text-muted-foreground">
              Updated {formatTime(updatedAt, true)}
            </span>
          ) : null}
          {inSettings ? null : (
            <>
              {autoUpdate ? null : (
                <Button variant="outline" onClick={refresh}>
                  <RefreshCw aria-hidden />
                  Update now
                </Button>
              )}
              <label className="flex cursor-pointer items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  role="switch"
                  checked={autoUpdate}
                  onChange={(event) => setAutoUpdate(event.target.checked)}
                  className="relative m-0 h-5 w-9 shrink-0 cursor-pointer appearance-none rounded-full border border-muted-foreground transition-colors before:absolute before:left-0.5 before:top-0.5 before:h-3.5 before:w-3.5 before:rounded-full before:bg-muted-foreground before:transition-transform before:content-[''] checked:border-primary checked:bg-primary checked:before:translate-x-4 checked:before:bg-primary-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
                />
                Update every minute
              </label>
            </>
          )}
          {inSettings ? (
            <Button ref={showButtonRef} disabled={nobody} onClick={() => onViewChange('tiles')}>
              <LayoutGrid aria-hidden />
              {nobody
                ? 'Show patients'
                : `Show ${selected.length} ${selected.length === 1 ? 'patient' : 'patients'}`}
            </Button>
          ) : (
            <Button
              ref={settingsButtonRef}
              variant="outline"
              onClick={() => onViewChange('settings')}
            >
              <SlidersHorizontal aria-hidden />
              Settings
            </Button>
          )}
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

        {inSettings ? (
          <>
            {moreSettings}
            <OverviewSettings cases={cases} selected={selected} onChange={onSelectedChange} />
          </>
        ) : (
          <>
            <div role="status" className="empty:-mt-3">
              {connectionLostSince !== null ? (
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
              {width === 0 ? null : (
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
                          connectionLost={connectionLostSince !== null}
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
          </>
        )}
      </div>
    </dialog>
  );
}
