import { citationLabel, splitSummary } from '../lib/citations';
import type { ExplainOutput } from '../types';

/** The model's text in a neutral box, after the measured values it must be checked against. */
export function AiSummary({ out, onCite }: { out: ExplainOutput; onCite: (id: string) => void }) {
  const s = out.summary!;
  const parts = splitSummary(s);
  const invalid = parts.filter((p) => p.type === 'cite' && !p.valid).length;
  return (
    <section aria-label="AI summary" className="rounded-xl border border-border border-l-4 border-l-[hsl(var(--slate-500))] bg-muted/40 px-4 py-3">
      <p className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        AI summary · {s.fallback ? 'the model gave no usable answer; these are the values that differ' : 'check it against the measured values'}
      </p>
      <p className="m-0 mt-2 max-w-[75ch] leading-relaxed">
        {parts.map((p, i) => {
          if (p.type === 'text') return <span key={i}>{p.text}</span>;
          if (!p.valid) {
            return (
              <s key={i} className="text-muted-foreground" title="The model made this reference up; it is not in the data">
                {citationLabel(p.id, out)}
              </s>
            );
          }
          return (
            <button key={i} type="button" onClick={() => onCite(p.id)}
              className="mx-0.5 rounded-md border border-border bg-background px-1.5 py-0.5 text-xs font-medium tabular-nums hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {citationLabel(p.id, out)}
            </button>
          );
        })}
      </p>
      <p className="m-0 mt-2 text-xs text-muted-foreground">
        {s.model ? `Model ${s.model}` : 'Model unknown'}
        {invalid ? ` · ${invalid} reference${invalid > 1 ? 's' : ''} not in the data, struck through` : ''}
      </p>
    </section>
  );
}
