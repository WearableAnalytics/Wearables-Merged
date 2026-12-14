import { useId, useState } from 'react';
import { Button } from '@/components/ui/button';
import { hintClass, inputClass, labelClass } from './fields';
import { METRICS } from '../lib/vocabulary';
import type { Cohort, Condition, RuleDetail, RuleSpec } from '../types';

const SHIFTS = /^\s*\d{2}:\d{2}(\s*,\s*\d{2}:\d{2})*\s*$/;
const MAX_CONDITIONS = 5;

type Row = { signal: string; op: '>=' | '<='; kind: 'z' | 'value'; threshold: string; persistence: string };

const toRow = (c: Condition): Row => ({
  signal: c.signal, op: c.op, kind: c.z !== null ? 'z' : 'value',
  threshold: String(c.z ?? c.value ?? ''), persistence: String(c.persistence_nights),
});

const fromRow = (r: Row): Condition => ({
  signal: r.signal, op: r.op,
  z: r.kind === 'z' ? Number(r.threshold) : null,
  value: r.kind === 'value' ? Number(r.threshold) : null,
  persistence_nights: Number(r.persistence),
});

function defaults(cohorts: Cohort[]): RuleSpec {
  return {
    kind: 'watch_rule', schema_version: 1, name: '', cohort_id: cohorts[0]?.cohort_id ?? 0, window_nights: 3, metrics: ['rhr'],
    expect: { match: 'any', min_coverage: 0.6, conditions: [{ signal: 'rhr', op: '>=', z: 2, value: null, persistence_nights: 2 }] },
    outputs: { report: true, chart: true, notify: true },
    schedule: { timezone: 'Europe/Berlin', shifts: ['07:00', '15:00', '23:00'], lead_minutes: 30 },
    cooldown_hours: 12,
  };
}

type Props = { rule: RuleDetail | null; cohorts: Cohort[]; onSave: (spec: RuleSpec) => Promise<void>; onCancel: () => void };

export function RuleEditor({ rule, cohorts, onSave, onCancel }: Props) {
  const id = useId();
  const spec = rule?.spec ?? defaults(cohorts);
  const [name, setName] = useState(spec.name);
  const [cohortId, setCohortId] = useState(String(spec.cohort_id));
  const [nights, setNights] = useState(String(spec.window_nights));
  const [metrics, setMetrics] = useState<string[]>(spec.metrics);
  const [match, setMatch] = useState<'any' | 'all'>(spec.expect?.match ?? 'any');
  const [coverage, setCoverage] = useState(String(Math.round((spec.expect?.min_coverage ?? 0.6) * 100)));
  const [rows, setRows] = useState<Row[]>((spec.expect?.conditions ?? []).map(toRow));
  const [notify, setNotify] = useState(spec.outputs.notify);
  const [shifts, setShifts] = useState(spec.schedule.shifts.join(', '));
  const [timezone, setTimezone] = useState(spec.schedule.timezone);
  const [lead, setLead] = useState(String(spec.schedule.lead_minutes));
  const [cooldown, setCooldown] = useState(String(spec.cooldown_hours));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const title = rule ? `Edit ${rule.name} (saves version ${rule.current_version + 1})` : 'New watch rule';

  const setRow = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const problem = !name.trim() ? 'Give the rule a name.'
      : !metrics.length ? 'Choose at least one measurement to show.'
      : !SHIFTS.test(shifts) ? 'Write the shift starts as HH:MM, separated by commas.'
      : rows.some((r) => r.threshold === '' || Number.isNaN(Number(r.threshold))) ? 'Give every condition a threshold.'
      : null;
    setError(problem);
    if (problem) return;
    const body: RuleSpec = {
      kind: 'watch_rule', schema_version: 1, name: name.trim(), cohort_id: Number(cohortId), window_nights: Number(nights),
      metrics: METRICS.map((m) => m.metric).filter((m) => metrics.includes(m)),
      expect: rows.length ? { match, conditions: rows.map(fromRow), min_coverage: Number(coverage) / 100 } : null,
      outputs: { report: true, chart: true, notify },
      schedule: { timezone: timezone.trim(), shifts: shifts.split(',').map((s) => s.trim()).filter(Boolean), lead_minutes: Number(lead) },
      cooldown_hours: Number(cooldown),
    };
    setSaving(true);
    try {
      await onSave(body);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const fieldset = 'grid gap-3 rounded-xl border border-border p-4';
  const legend = 'px-1 text-sm font-semibold';
  return (
    <form aria-label={title} onSubmit={submit} noValidate className="surface-card grid max-w-4xl gap-4 p-4">
      <h2 className="text-section-title">{title}</h2>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className={labelClass}>Name<input className={inputClass} maxLength={200} value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className={labelClass}>Patient group
          <select className={inputClass} value={cohortId} onChange={(e) => setCohortId(e.target.value)}>
            {cohorts.map((c) => <option key={c.cohort_id} value={c.cohort_id}>{c.name} ({c.patient_ids.length} patients)</option>)}
          </select>
        </label>
        <div className="grid gap-1">
          <label className={labelClass}>Nights to look at
            <input type="number" min={1} max={14} className={inputClass} value={nights} aria-describedby={`${id}-nights`} onChange={(e) => setNights(e.target.value)} />
          </label>
          <span id={`${id}-nights`} className={hintClass}>1 to 14, up to the night before the shift</span>
        </div>
      </div>

      <fieldset className={fieldset}>
        <legend className={legend}>Show in the report</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {METRICS.map((m) => (
            <label key={m.metric} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={metrics.includes(m.metric)}
                onChange={(e) => setMetrics(e.target.checked ? [...metrics, m.metric] : metrics.filter((x) => x !== m.metric))} />
              {m.label}
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset className={fieldset}>
        <legend className={legend}>When does a patient need attention?</legend>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className={labelClass}>A patient needs attention when
            <select className={inputClass} value={match} onChange={(e) => setMatch(e.target.value as 'any' | 'all')}>
              <option value="any">any condition holds</option>
              <option value="all">all conditions hold</option>
            </select>
          </label>
          <label className={labelClass}>Count a night only with coverage of at least (%)
            <input type="number" min={0} max={100} step={5} className={inputClass} value={coverage} onChange={(e) => setCoverage(e.target.value)} />
          </label>
        </div>
        {rows.map((r, i) => (
          <fieldset key={i} className="grid items-end gap-2 sm:grid-cols-[2fr_1fr_1.3fr_1fr_1fr_auto]">
            <legend className="sr-only">Condition {i + 1}</legend>
            <label className={labelClass}>Measurement
              <select className={inputClass} value={r.signal} onChange={(e) => setRow(i, { signal: e.target.value })}>
                {METRICS.map((m) => <option key={m.metric} value={m.metric}>{m.label}</option>)}
              </select>
            </label>
            <label className={labelClass}>Is
              <select className={inputClass} value={r.op} onChange={(e) => setRow(i, { op: e.target.value as '>=' | '<=' })}>
                <option value=">=">at least</option><option value="<=">at most</option>
              </select>
            </label>
            <label className={labelClass}>Compared with
              <select className={inputClass} value={r.kind} onChange={(e) => setRow(i, { kind: e.target.value as 'z' | 'value' })}>
                <option value="z">own baseline</option><option value="value">a fixed value</option>
              </select>
            </label>
            <label className={labelClass}>Threshold
              <input type="number" step="any" className={inputClass} value={r.threshold} onChange={(e) => setRow(i, { threshold: e.target.value })} />
            </label>
            <label className={labelClass}>Nights in a row
              <input type="number" min={1} max={14} className={inputClass} value={r.persistence} onChange={(e) => setRow(i, { persistence: e.target.value })} />
            </label>
            <Button type="button" variant="ghost" onClick={() => setRows(rows.filter((_, j) => j !== i))} aria-label={`Remove condition ${i + 1}`}>Remove</Button>
          </fieldset>
        ))}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" variant="outline" size="sm" disabled={rows.length >= MAX_CONDITIONS}
            onClick={() => setRows([...rows, { signal: 'rhr', op: '>=', kind: 'z', threshold: '2', persistence: '1' }])}>
            Add condition
          </Button>
          <span className={hintClass}>Up to five. Without conditions the rule only reports and never notifies.</span>
        </div>
      </fieldset>

      <fieldset className={fieldset}>
        <legend className={legend}>Shifts</legend>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="grid gap-1">
            <label className={labelClass}>Shift starts
              <input className={inputClass} value={shifts} aria-describedby={`${id}-shifts`} onChange={(e) => setShifts(e.target.value)} />
            </label>
            <span id={`${id}-shifts`} className={hintClass}>e.g. 07:00, 15:00, 23:00</span>
          </div>
          <label className={labelClass}>Time zone<input className={inputClass} value={timezone} onChange={(e) => setTimezone(e.target.value)} /></label>
          <label className={labelClass}>Report ready (minutes before)
            <input type="number" min={0} max={180} className={inputClass} value={lead} onChange={(e) => setLead(e.target.value)} />
          </label>
          <label className={labelClass}>Repeat a notification after (hours)
            <input type="number" min={0} max={168} className={inputClass} value={cooldown} onChange={(e) => setCooldown(e.target.value)} />
          </label>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} />
          Notify about patients who need attention
        </label>
      </fieldset>

      {error ? <p role="alert" className="m-0 text-sm text-destructive">{error}</p> : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={saving}>{rule ? 'Save new version' : 'Create rule (as draft)'}</Button>
        <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}
