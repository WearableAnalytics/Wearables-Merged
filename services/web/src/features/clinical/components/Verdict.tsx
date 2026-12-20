import { cn } from '@/lib/utils';
import { VERDICTS, VERDICT_ORDER } from '../lib/vocabulary';
import type { Verdict } from '../types';

export function VerdictChip({ verdict, label, className }: { verdict: Verdict | null; label?: string; className?: string }) {
  if (!verdict) return <span className="text-sm text-muted-foreground">{label ?? 'No verdict'}</span>;
  return (
    <span className={cn(`v-${verdict} inline-flex items-center gap-1 whitespace-nowrap text-sm`, className)} title={VERDICTS[verdict].hint}>
      <span className="verdict-glyph" aria-hidden="true" />
      {label ?? VERDICTS[verdict].label}
    </span>
  );
}

export function VerdictLegend({ note }: { note?: string }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
      <ul className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0" aria-label="Legend">
        {VERDICT_ORDER.map((v) => (
          <li key={v}>
            <VerdictChip verdict={v} className="text-xs" />
          </li>
        ))}
      </ul>
      {note ? <span>{note}</span> : null}
    </div>
  );
}
