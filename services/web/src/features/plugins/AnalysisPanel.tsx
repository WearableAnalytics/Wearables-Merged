import { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { appRuntimeConfig } from '@/config/runtimeConfig';
import { useTheme } from '@/context/ThemeContext';
import { cn } from '@/lib/utils';
import { AnalysisIcon } from './analysisIcon';
import type { AnalysisView } from './api';
import { PluginPage } from './PluginPage';

const RANGES = [
  { days: 7, label: '7 days' },
  { days: 30, label: '30 days' },
  { days: 90, label: '3 months' },
  { days: 365, label: '1 year' },
];

type AnalysisPanelProps = {
  pluginName: string;
  pluginTitle: string;
  /** those of one plugin */
  analyses: AnalysisView[];
  selected: AnalysisView;
  onSelect: (analysis: AnalysisView) => void;
  onClose: () => void;
  caseToken: string;
  patientLabel: string;
};

/** One analysis of one patient, over the patient page. */
export function AnalysisPanel({
  pluginName,
  pluginTitle,
  analyses,
  selected,
  onSelect,
  onClose,
  caseToken,
  patientLabel,
}: AnalysisPanelProps) {
  const { isDark } = useTheme();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [chosenDays, setChosenDays] = useState<number | null>(null);
  const [wantsSameScale, setWantsSameScale] = useState(false);
  const [live, setLive] = useState(false);
  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || dialog.open) return;
    dialog.showModal();
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = overflow;
    };
  }, []);

  const days = chosenDays ?? selected.days ?? 30;
  const ranges = RANGES.some((range) => range.days === days)
    ? RANGES
    : [...RANGES, { days, label: `${days} days` }].sort((a, b) => a.days - b.days);
  const sameScale = wantsSameScale && selected.sameScale === true;
  const url = `${appRuntimeConfig.grafanaProxyUrl}/embed?${new URLSearchParams({
    deviceId: caseToken,
    dashboardUid: sameScale ? `${selected.id}-same-scale` : selected.id,
    from: `now-${days}d`,
    to: 'now',
    theme: isDark ? 'dark' : 'light',
    ...(live ? { refresh: '30s' } : {}),
  }).toString()}`;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="analysis-title"
      onClose={onClose}
      onClick={(event) => {
        if (event.target === event.currentTarget) dialogRef.current?.close();
      }}
      className={
        'm-auto h-[calc(100dvh-2rem)] max-h-none w-[min(80rem,calc(100vw-2rem))] max-w-none overflow-hidden rounded-2xl border border-border ' +
        'bg-card p-0 text-card-foreground shadow-[var(--shadow-modal)] backdrop:bg-[hsl(var(--slate-900)/0.6)]'
      }
    >
      <div className="flex h-full flex-col">
        <header className="shrink-0 border-b border-border px-4 pb-3 pt-4 sm:px-5">
          <div className="flex flex-col-reverse gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
            <div className="flex min-w-0 items-start gap-3">
              <AnalysisIcon name={selected.icon} className="mt-1 h-7 w-7 shrink-0 text-primary" />
              <div className="min-w-0">
                <h2 id="analysis-title" className="m-0 text-xl font-bold leading-tight text-foreground">
                  {selected.title}
                </h2>
                <p className="m-0 mt-0.5 text-sm text-muted-foreground">{selected.description}</p>
              </div>
            </div>
            <div className="flex shrink-0 items-center justify-between gap-3">
              <div className="max-w-[20rem] text-sm sm:text-right">
                <p className="m-0 truncate font-bold text-foreground" title={patientLabel}>
                  {patientLabel}
                </p>
                <p className="m-0 text-muted-foreground">{pluginTitle}</p>
              </div>
              <Button variant="outline" size="icon" onClick={() => dialogRef.current?.close()} aria-label="Close analysis">
                <X aria-hidden />
              </Button>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
            {analyses.length > 1 ? (
              <Choice
                label="Analysis"
                options={analyses.map((analysis) => ({ key: analysis.id, label: analysis.title }))}
                value={selected.id}
                onChange={(id) => {
                  const next = analyses.find((analysis) => analysis.id === id);
                  if (next) onSelect(next);
                }}
              />
            ) : (
              <span />
            )}
            <p className="m-0 text-sm text-muted-foreground">For research. Not a diagnosis.</p>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              {selected.sameScale ? (
                <label
                  className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium text-foreground"
                  title="Fixed axes with lines in 10 % steps, rhythm maps in whole hours. Use it to compare two patients or two windows side by side."
                >
                  <input
                    type="checkbox"
                    role="switch"
                    checked={wantsSameScale}
                    onChange={(event) => setWantsSameScale(event.target.checked)}
                    className="h-4 w-4 accent-primary"
                  />
                  Fixed grid for comparing
                </label>
              ) : null}
              <label
                className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium text-foreground"
                title="Looks for new results every 30 seconds. Most results are new once an hour or once a day. Not for monitoring a patient."
              >
                <input
                  type="checkbox"
                  role="switch"
                  checked={live}
                  onChange={(event) => setLive(event.target.checked)}
                  className="h-4 w-4 accent-primary"
                />
                Update every 30 seconds
              </label>
              {selected.page ? null : (
                <Choice
                  label="Time range"
                  options={ranges.map((range) => ({ key: String(range.days), label: range.label }))}
                  value={String(days)}
                  onChange={(key) => setChosenDays(Number(key))}
                />
              )}
            </div>
          </div>
        </header>
        <div className="relative min-h-0 flex-1">
          {selected.page ? (
            <PluginPage key={selected.id} plugin={pluginName} id={selected.id} title={`${selected.title}, ${patientLabel}`} caseToken={caseToken} live={live} />
          ) : (
            <>
              {loadedUrl === url ? null : (
                <p role="status" className="absolute inset-x-0 top-10 m-0 text-center text-sm text-muted-foreground">
                  Loading the results…
                </p>
              )}
              <iframe
                key={url}
                src={url}
                title={`${selected.title}, ${patientLabel}`}
                onLoad={() => setLoadedUrl(url)}
                className={cn('h-full w-full border-0', loadedUrl === url ? 'opacity-100' : 'opacity-0')}
              />
            </>
          )}
        </div>
      </div>
    </dialog>
  );
}

type ChoiceProps = {
  label: string;
  options: { key: string; label: string }[];
  value: string;
  onChange: (key: string) => void;
};

export function Choice({ label, options, value, onChange }: ChoiceProps) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap gap-1 rounded-xl bg-muted p-1">
      {options.map((option) => (
        <button
          key={option.key}
          type="button"
          aria-pressed={option.key === value}
          onClick={() => onChange(option.key)}
          className={cn(
            'rounded-lg px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
            option.key === value
              ? 'bg-primary text-primary-foreground'
              : 'text-foreground hover:bg-background',
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
