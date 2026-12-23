import { useEffect, useRef, useState } from 'react';
import { ChartSpline, Settings2, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { cn } from '@/lib/utils';
import { AnalysisIcon } from './analysisIcon';
import { AnalysisPanel } from './AnalysisPanel';
import type { AnalysisView } from './api';
import { usePlugins } from './usePlugins';

type AnalysisButtonProps = {
  /** what the dashboards are embedded with; grafana-proxy turns it into the patient */
  caseToken: string | null | undefined;
  /** shown above the results, so that they cannot be taken for those of someone else */
  patientLabel: string;
};

/**
 * The round button on the patient page. It offers the analyses of all plugins by the question they answer and opens
 * the chosen one over the page. Without an analysis for this user there is no button.
 */
export function AnalysisButton({ caseToken, patientLabel }: AnalysisButtonProps) {
  const { plugins } = usePlugins();
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [selected, setSelected] = useState<AnalysisView | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const firstItemRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!isMenuOpen) return;
    firstItemRef.current?.focus();
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setIsMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setIsMenuOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [isMenuOpen]);

  const groups = (plugins ?? []).filter((plugin) => plugin.dashboards.length > 0);
  if (!caseToken || groups.length === 0) return null;
  const analyses = groups.flatMap((plugin) => plugin.dashboards);
  const canManage = groups.some((plugin) => plugin.canConfigure || plugin.canExport);

  return (
    <div ref={rootRef} className="fixed bottom-5 right-5 z-40 flex flex-col items-end gap-3 print:hidden">
      {isMenuOpen ? (
        <section
          id="analysis-menu"
          aria-labelledby="analysis-menu-title"
          className={
            'max-h-[calc(100vh-12rem)] w-[min(24rem,calc(100vw-2.5rem))] origin-bottom-right overflow-y-auto rounded-2xl border ' +
            'border-border bg-popover p-2 text-popover-foreground shadow-[var(--shadow-modal)] ' +
            'animate-in fade-in-0 zoom-in-95 duration-150 motion-reduce:animate-none'
          }
        >
          <h2 id="analysis-menu-title" className="m-0 px-3 pb-1 pt-2 text-base font-bold text-foreground">
            What do you want to know?
          </h2>
          {groups.map((plugin) => (
            <div key={plugin.name}>
              {groups.length > 1 ? (
                <h3 className="m-0 px-3 pb-1 pt-3 text-xs font-medium text-muted-foreground">{plugin.title}</h3>
              ) : null}
              <ul className="m-0 list-none p-0">
                {plugin.dashboards.map((analysis) => (
                  <li key={analysis.id}>
                    <button
                      ref={analysis === analyses[0] ? firstItemRef : undefined}
                      type="button"
                      onClick={() => {
                        setIsMenuOpen(false);
                        setSelected(analysis);
                      }}
                      className={
                        'flex w-full items-start gap-3 rounded-xl px-3 py-2.5 text-left transition-colors hover:bg-muted ' +
                        'focus-visible:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'
                      }
                    >
                      <AnalysisIcon name={analysis.icon} className="mt-0.5 h-6 w-6 shrink-0 text-primary" />
                      <span className="min-w-0">
                        <span className="block text-sm font-bold text-foreground">{analysis.title}</span>
                        <span className="block text-sm leading-snug text-muted-foreground">{analysis.description}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
          <div className="mt-1 flex items-center justify-between gap-3 border-t border-border px-3 pb-1 pt-2.5 text-xs text-muted-foreground">
            <span>For research. Not a diagnosis.</span>
            {canManage ? (
              <Link to="/plugins" className="inline-flex items-center gap-1.5 font-medium text-foreground hover:underline">
                <Settings2 aria-hidden className="h-3.5 w-3.5" />
                Settings and export
              </Link>
            ) : null}
          </div>
        </section>
      ) : null}
      <button
        ref={buttonRef}
        type="button"
        aria-expanded={isMenuOpen}
        aria-controls="analysis-menu"
        onClick={() => setIsMenuOpen((open) => !open)}
        className={cn(
          'flex h-[4.75rem] w-[4.75rem] flex-col items-center justify-center gap-0.5 rounded-full bg-primary text-primary-foreground',
          'shadow-lg transition-[background-color,box-shadow] duration-200 hover:bg-primary/90 hover:shadow-xl',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2',
        )}
      >
        {isMenuOpen ? <X aria-hidden className="h-6 w-6" /> : <ChartSpline aria-hidden className="h-6 w-6" />}
        <span className="text-[11px] font-bold leading-tight">{isMenuOpen ? 'Close' : 'Analyses'}</span>
      </button>
      {selected ? (
        <AnalysisPanel
          analyses={analyses}
          selected={selected}
          onSelect={setSelected}
          onClose={() => {
            setSelected(null);
            buttonRef.current?.focus();
          }}
          caseToken={caseToken}
          patientLabel={patientLabel}
        />
      ) : null}
    </div>
  );
}
