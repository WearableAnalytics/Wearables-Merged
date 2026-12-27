import { Fragment, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { cn } from '@/lib/utils';
import { fmtDateTime, fmtDay, fmtShortDay } from '../lib/format';
import { missingLine, notificationLine, notMeasuredLine, reasonLine } from '../lib/reasons';
import { VERDICTS, VERDICT_ORDER } from '../lib/vocabulary';
import type { Directory } from '../lib/usePatients';
import type { MetricRow, Report, ReviewOutput, ReviewPatient, Rule, Verdict } from '../types';
import { ObservationTable } from './ObservationTable';
import { VerdictChip } from './Verdict';

function nightVerdict(p: ReviewPatient, day: string): Verdict | null {
  if (p.verdict === 'not_evaluable') return 'not_evaluable';
  if (p.reasons.some((r) => r.days.includes(day))) return 'deviates';
  if (Object.values(p.missing).some((days) => days.includes(day))) return 'no_data';
  return p.verdict ? 'as_expected' : null;
}

/** The patient's values with the rule's view of each night: met a condition, missing, or fine. */
function ruleDays(p: ReviewPatient): MetricRow[] {
  return p.metrics.map((m) => ({
    ...m,
    days: m.days.map((d) => {
      if (p.reasons.some((r) => r.signal === m.metric && r.days.includes(d.day))) return { ...d, verdict: 'deviates' as const };
      if ((p.missing[m.metric] ?? []).includes(d.day) || d.value === null) return { ...d, verdict: 'no_data' as const };
      return { ...d, verdict: null };
    }),
  }));
}

function Nights({ p, nights }: { p: ReviewPatient; nights: string[] }) {
  const label = nights.map((d) => `${fmtDay(d)}: ${VERDICTS[nightVerdict(p, d) ?? 'as_expected'].label}`).join(', ');
  return (
    <span role="img" aria-label={`Nights: ${label}`} className="inline-grid grid-flow-col gap-1">
      {nights.map((d) => {
        const v = nightVerdict(p, d);
        return (
          <span key={d} title={`${fmtDay(d)}: ${v ? VERDICTS[v].label : 'no verdict'}`}
            className={cn('night grid h-6 w-7 place-items-center rounded text-[0.7rem] tabular-nums', v && `v-${v}`)}>
            {new Date(`${d}T12:00:00Z`).getUTCDate()}
          </span>
        );
      })}
    </span>
  );
}

function whyLines(p: ReviewPatient): string[] {
  return [...p.reasons.map(reasonLine), ...Object.entries(p.missing).map(([metric, days]) => missingLine(metric, days))];
}

/** Below 640 px: one card per patient, the table's columns stacked. */
function PatientCard({ p, out, name }: { p: ReviewPatient; out: ReviewOutput; name: string }) {
  const lines = whyLines(p);
  return (
    <li className="surface-subtle grid gap-2 p-3">
      <div className="flex items-start justify-between gap-2">
        <span>
          <span className="font-medium">{name}</span>
          <span className="block text-xs text-muted-foreground">{p.sources.map((s) => s.label).join(', ') || 'No device'}</span>
          {p.not_evaluable.length ? <span className="block text-xs text-muted-foreground">{notMeasuredLine(p.not_evaluable)}</span> : null}
        </span>
        <VerdictChip verdict={p.verdict} />
      </div>
      {p.note ? <p className="m-0 text-sm text-muted-foreground">{p.note}</p> : lines.length ? (
        <ul className="m-0 grid list-none gap-0.5 p-0 text-sm">{lines.map((l) => <li key={l}>{l}</li>)}</ul>
      ) : null}
      <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <Nights p={p} nights={out.nights} />
        <span>{notificationLine(p)}</span>
      </div>
    </li>
  );
}

function PatientRow({ p, out, name }: { p: ReviewPatient; out: ReviewOutput; name: string }) {
  const [open, setOpen] = useState(false);
  const lines = whyLines(p);
  const sent = notificationLine(p);
  return (
    <Fragment>
      <tr className="table-row align-top">
        <td className="px-3 py-2">
          <span className="font-medium">{name}</span>
          <span className="block text-xs text-muted-foreground">{p.sources.map((s) => s.label).join(', ') || 'No device'}</span>
          {p.not_evaluable.length ? <span className="block text-xs text-muted-foreground">{notMeasuredLine(p.not_evaluable)}</span> : null}
        </td>
        <td className="px-3 py-2"><VerdictChip verdict={p.verdict} /></td>
        <td className="px-3 py-2">
          {p.note ? <span className="text-muted-foreground">{p.note}</span>
            : lines.length ? (
              <ul className="m-0 grid list-none gap-0.5 p-0 text-sm">{lines.map((l) => <li key={l}>{l}</li>)}</ul>
            ) : <span className="text-muted-foreground">Nothing unusual</span>}
        </td>
        <td className="px-3 py-2"><Nights p={p} nights={out.nights} /></td>
        <td className="px-3 py-2 text-sm">
          {p.notified ? sent : sent ? <span className="text-muted-foreground">{sent}</span> : null}
        </td>
        <td className="px-2 py-2">
          <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <span className="sr-only">Show values of {name}</span>
            <ChevronDown aria-hidden className={cn('size-4 transition-transform motion-reduce:transition-none', open && 'rotate-180')} />
          </button>
        </td>
      </tr>
      <tr hidden={!open}>
        <td colSpan={6} className="bg-background px-3 pb-4 pt-2">
          {open ? <ObservationTable metrics={ruleDays(p)} days={out.nights} sources={p.sources} /> : null}
        </td>
      </tr>
    </Fragment>
  );
}

export function ShiftReport({ report, rule, directory }: { report: Report; rule?: Rule; directory: Directory }) {
  const out = report.output;
  const title = out?.rule_name ?? rule?.name ?? 'Watch rule';
  if (!out) {
    return (
      <section className="surface-card grid gap-3 p-4">
        <h2 className="text-section-title">{title}</h2>
        <StatusCallout tone="error" message={report.error || 'This report has no result.'} />
      </section>
    );
  }
  const muted = rule?.muted_until && new Date(rule.muted_until) > new Date() ? rule.muted_until : null;
  return (
    <section className="surface-card grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3 p-4" aria-label={title}>
      <header className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 className="text-section-title">{title}</h2>
        <span className="text-sm tabular-nums text-muted-foreground">
          Report of {fmtDateTime(out.slot_at, out.timezone)} for nights up to {fmtDay(out.as_of)}
        </span>
        {report.trigger === 'chat' ? <span className="rounded-full border border-border px-2 text-xs">Run by hand</span> : null}
        {muted ? <span className="rounded-full border border-dashed border-border px-2 text-xs">Muted until {fmtDateTime(muted, out.timezone)}</span> : null}
      </header>
      {out.stale ? (
        <StatusCallout tone="warning"
          message={`The night before the shift is not in yet. This report uses data up to ${out.data_as_of ? fmtShortDay(out.data_as_of) : 'no night'}.`} />
      ) : null}
      {out.expectations.length ? (
        <p className="m-0 text-sm text-muted-foreground">Needs attention when {out.match === 'all' ? 'all' : 'any'} of: {out.expectations.join('; ')}.</p>
      ) : null}
      <ul aria-label="Counts" className="m-0 flex list-none flex-wrap gap-x-5 gap-y-1 p-0 text-sm">
        {VERDICT_ORDER.map((v) => (
          <li key={v}><VerdictChip verdict={v} /> <b className="tabular-nums">{out.counts[v]}</b></li>
        ))}
      </ul>
      <ul aria-label="Patients" className="m-0 grid list-none gap-2 p-0 sm:hidden">
        {out.patients.map((p) => <PatientCard key={p.patient_id} p={p} out={out} name={directory.name(p.patient_id)} />)}
      </ul>
      <div className="hidden overflow-x-auto sm:block">
        <table className="table-grid min-w-[46rem]">
          <thead className="table-head">
            <tr>
              {['Patient', 'Status', 'Why', 'Nights', 'Notification'].map((h) => <th key={h} scope="col" className="px-3 py-2">{h}</th>)}
              <th scope="col"><span className="sr-only">Values</span></th>
            </tr>
          </thead>
          <tbody>
            {out.patients.map((p) => <PatientRow key={p.patient_id} p={p} out={out} name={directory.name(p.patient_id)} />)}
          </tbody>
        </table>
      </div>
    </section>
  );
}
