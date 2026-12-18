import { cn } from '@/lib/utils';
import { fmtDay, fmtNumber, fmtSd, fmtShortDay } from '../lib/format';
import { VERDICTS } from '../lib/vocabulary';
import type { MetricDay, MetricRow, Source } from '../types';

type Props = { metrics: MetricRow[]; days: string[]; sources: Source[]; cited?: string | null };

function sourceLine(m: MetricRow, sources: Source[]) {
  const device = sources.find((s) => s.source_key === m.source_key)?.label ?? 'Device';
  return `${device}, ${m.kind === 'summary' ? 'vendor value' : 'own readings'}`;
}

function cellTitle(m: MetricRow, d: MetricDay) {
  return [
    `${m.label}, ${fmtDay(d.day)}`,
    d.value === null ? `missing (coverage ${Math.round(d.coverage * 100)}%)` : `${fmtNumber(d.value)} ${m.unit}`,
    d.baseline === null ? 'no baseline yet' : `baseline ${fmtNumber(d.baseline)}`,
    d.z === null ? '' : `${fmtSd(d.z)} from own baseline`,
    d.verdict ? VERDICTS[d.verdict].label : '',
  ].filter(Boolean).join(' · ');
}

/** The value, and the distance from the baseline only where the day deviates; the rest is in the tooltip. */
function CellBody({ d }: { d: MetricDay }) {
  if (d.value === null) return <span className="text-muted-foreground">missing</span>;
  return (
    <>
      {fmtNumber(d.value)}
      {d.verdict === 'deviates' && d.z !== null ? (
        <small className="block text-[0.7rem] font-medium text-[hsl(var(--verdict-deviates))]">{fmtSd(d.z)}</small>
      ) : null}
    </>
  );
}

/** Measured values: a table from 640 px up, one card per measurement (the last three nights) below. */
export function ObservationTable({ metrics, days, sources, cited }: Props) {
  const measured = metrics.filter((m) => m.kind !== null);
  const unmeasured = metrics.filter((m) => m.kind === null);
  return (
    <>
      <div className="hidden overflow-x-auto sm:block">
        <table className="table-grid">
          <thead className="table-head">
            <tr>
              <th scope="col" className="px-3 py-2">Measurement</th>
              {days.map((d) => (
                <th key={d} scope="col" className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{fmtDay(d)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {measured.map((m) => {
              const byDay = new Map(m.days.map((d) => [d.day, d]));
              return (
                <tr key={m.metric} className="table-row">
                  <th scope="row" className="px-3 py-2 text-left font-medium" title={m.caveat ?? undefined}>
                    {m.label} <span className="font-normal text-muted-foreground">({m.unit})</span>
                    <span className="block text-xs font-normal text-muted-foreground">{sourceLine(m, sources)}</span>
                  </th>
                  {days.map((day) => {
                    const d = byDay.get(day);
                    if (!d) return <td key={day} />;
                    return (
                      <td
                        key={day}
                        data-testid={d.evidence_id ? `cell-${d.evidence_id}` : undefined}
                        data-cited={d.evidence_id !== null && d.evidence_id === cited ? 'true' : undefined}
                        id={d.evidence_id ? `ev-${d.evidence_id}` : undefined}
                        className={cn('obs-cell px-2 py-2 text-right tabular-nums', d.verdict && `v-${d.verdict}`)}
                        title={cellTitle(m, d)}
                      >
                        <CellBody d={d} />
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <ul className="m-0 grid list-none gap-2 p-0 sm:hidden">
        {measured.map((m) => (
          <li key={m.metric} className="surface-subtle p-3">
            <p className="m-0 text-sm font-medium">{m.label} <span className="font-normal text-muted-foreground">({m.unit})</span></p>
            <dl className="m-0 mt-2 grid grid-cols-3 gap-2 text-sm tabular-nums">
              {m.days.slice(-3).map((d) => (
                <div key={d.day} className={cn('obs-cell rounded-md px-2 py-1', d.verdict && `v-${d.verdict}`)} title={cellTitle(m, d)}>
                  <dt className="text-xs text-muted-foreground">{fmtShortDay(d.day)}</dt>
                  <dd className="m-0"><CellBody d={d} /></dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ul>

      {unmeasured.length ? (
        <p className="m-0 mt-2 text-xs text-muted-foreground">
          Not measured by this patient's device: {unmeasured.map((m) => m.label).join(', ')}
        </p>
      ) : null}
    </>
  );
}
