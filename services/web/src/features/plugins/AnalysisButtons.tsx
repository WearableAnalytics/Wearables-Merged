import { useEffect, useRef, useState } from 'react';
import { Settings2, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { cn } from '@/lib/utils';
import { AnalysisIcon } from './analysisIcon';
import { AnalysisPanel } from './AnalysisPanel';
import type { AnalysisView, Plugin } from './api';
import { usePlugins } from './usePlugins';

type AnalysisButtonsProps = {
  /** what the dashboards are embedded with; grafana-proxy turns it into the patient. undefined while the case is loading */
  caseToken: string | null | undefined;
  /** shown above the results, so that they cannot be taken for those of someone else */
  patientLabel: string;
};

/**
 * One round button per plugin on the patient page. It offers the analyses of this plugin by the question they answer and
 * opens the chosen one over the page. A plugin without an analysis for this user has no button.
 */
export function AnalysisButtons({ caseToken, patientLabel }: AnalysisButtonsProps) {
  const { plugins, error } = usePlugins();
  const [menuOf, setMenuOf] = useState<string | null>(null);
  const [selected, setSelected] = useState<{ plugin: Plugin; analysis: AnalysisView } | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const firstItemRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!menuOf) return;
    firstItemRef.current?.focus();
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setMenuOf(null);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setMenuOf(null);
      buttonRefs.current[menuOf]?.focus();
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [menuOf]);

  const offered = (plugins ?? []).filter((plugin) => plugin.dashboards.length > 0);
  if (caseToken !== undefined && (error || (!caseToken && offered.length > 0))) {
    return (
      <p
        role="status"
        className="fixed bottom-5 right-5 z-40 m-0 max-w-xs rounded-xl border border-border bg-popover px-3 py-2 text-xs text-muted-foreground shadow-lg print:hidden"
      >
        {error
          ? `The analyses of the plugins are not shown, because their list could not be loaded (${error}). Reload the page to try again.`
          : 'The analyses of the plugins are not shown, because this case has no access token.'}
      </p>
    );
  }
  if (!caseToken || offered.length === 0) return null;
  const open = offered.find((plugin) => plugin.name === menuOf);

  return (
    <div ref={rootRef} className="fixed bottom-5 right-5 z-40 flex items-end gap-3 print:hidden">
      {open ? (
        <section
          id="analysis-menu"
          aria-labelledby="analysis-menu-title"
          className={
            'max-h-[calc(100dvh-7rem)] w-[min(24rem,calc(100vw-8.5rem))] origin-bottom-right overflow-y-auto rounded-2xl border ' +
            'border-border bg-popover p-2 text-popover-foreground shadow-[var(--shadow-modal)] ' +
            'animate-in fade-in-0 zoom-in-95 duration-150 motion-reduce:animate-none'
          }
        >
          <h2 id="analysis-menu-title" className="m-0 px-3 pb-1 pt-2 text-base font-bold text-foreground">
            {open.title}
          </h2>
          <ul className="m-0 list-none p-0">
            {open.dashboards.map((analysis, index) => (
              <li key={analysis.id}>
                <button
                  ref={index === 0 ? firstItemRef : undefined}
                  type="button"
                  onClick={() => {
                    setMenuOf(null);
                    setSelected({ plugin: open, analysis });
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
          <div className="mt-1 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-border px-3 pb-1 pt-2.5 text-xs text-muted-foreground">
            <span>For research. Not a diagnosis.</span>
            {open.canConfigure || open.canExport ? (
              <Link
                to={`/plugins#plugin-${open.name}`}
                className="inline-flex items-center gap-1.5 font-medium text-foreground hover:underline"
              >
                <Settings2 aria-hidden className="h-3.5 w-3.5" />
                Settings and export
              </Link>
            ) : null}
          </div>
        </section>
      ) : null}
      <div className="flex flex-col gap-3">
        {offered.map((plugin) => {
          const isOpen = plugin === open;
          return (
            <button
              key={plugin.name}
              ref={(element) => {
                buttonRefs.current[plugin.name] = element;
              }}
              type="button"
              title={plugin.title}
              aria-expanded={isOpen}
              aria-controls="analysis-menu"
              onClick={() => setMenuOf(isOpen ? null : plugin.name)}
              className={cn(
                'flex h-[4.75rem] w-[4.75rem] flex-col items-center justify-center gap-0.5 rounded-full bg-primary text-primary-foreground',
                'shadow-lg transition-[background-color,box-shadow] duration-200 hover:bg-primary/90 hover:shadow-xl',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2',
              )}
            >
              {isOpen ? <X aria-hidden className="h-6 w-6" /> : <AnalysisIcon name={plugin.icon} className="h-6 w-6" />}
              <span className="line-clamp-2 max-w-[4.25rem] text-center text-[11px] font-bold leading-[1.1]">{plugin.shortTitle}</span>
            </button>
          );
        })}
      </div>
      {selected ? (
        <AnalysisPanel
          pluginName={selected.plugin.name}
          pluginTitle={selected.plugin.title}
          analyses={selected.plugin.dashboards}
          selected={selected.analysis}
          onSelect={(analysis) => setSelected({ ...selected, analysis })}
          onClose={() => {
            setSelected(null);
            buttonRefs.current[selected.plugin.name]?.focus();
          }}
          caseToken={caseToken}
          patientLabel={patientLabel}
        />
      ) : null}
    </div>
  );
}
