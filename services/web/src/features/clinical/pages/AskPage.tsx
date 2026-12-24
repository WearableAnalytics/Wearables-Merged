// Ask about one patient: choose the patient and the nights, ask, and read a rule-based conclusion, the AI summary
// with readable citations, then the measured values. The open question is in the URL (?task=) so it survives reloads.
import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { cn } from '@/lib/utils';
import { ApiError, chatApi } from '../api';
import { AiSummary } from '../components/AiSummary';
import { ObservationTable } from '../components/ObservationTable';
import { SeriesChart } from '../components/SeriesChart';
import { VerdictLegend } from '../components/Verdict';
import { hintClass, inputClass, labelClass } from '../components/fields';
import { contextEntry } from '../lib/citations';
import { addDays, dayRange, daysBetween, fmtDateTime, fmtDay, fmtShortDay } from '../lib/format';
import { explainHeadline } from '../lib/headline';
import { usePatients, type Directory } from '../lib/usePatients';
import type { ExplainOutput, ExplainTask, TaskStatus, TaskSummary } from '../types';
import '../clinical.css';

const MAX_NIGHTS = 14;
const DONE: TaskStatus[] = ['finished', 'failed', 'expired', 'superseded'];
const POLL = { first: 800, factor: 1.6, max: 8000, tries: 40, errorsInARow: 3 };

const STATUS: Record<TaskStatus, { word: string; verdict: string }> = {
  pending: { word: 'Waiting', verdict: 'no_data' },
  processing: { word: 'Running', verdict: 'no_data' },
  finished: { word: 'Answered', verdict: 'as_expected' },
  failed: { word: 'Failed', verdict: 'deviates' },
  expired: { word: 'Expired', verdict: 'deviates' },
  superseded: { word: 'Replaced', verdict: 'not_evaluable' },
};

type Form = { patientId: string; start: string; end: string; text: string };
type Waiting = { status: TaskStatus; seconds: number } | null;

export function AskPage() {
  const { directory, error: loadError } = usePatients(chatApi.patients);
  const [params, setParams] = useSearchParams();
  const taskId = params.get('task') ? Number(params.get('task')) : null;
  const [form, setForm] = useState<Form>({ patientId: '', start: '', end: '', text: '' });
  const [formError, setFormError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [task, setTask] = useState<ExplainTask | null>(null);
  const [waiting, setWaiting] = useState<Waiting>(null);
  const [taskError, setTaskError] = useState<string | null>(null);
  const [recent, setRecent] = useState<TaskSummary[] | null>(null);
  const [recentError, setRecentError] = useState<string | null>(null);

  const loadRecent = useCallback(() => {
    chatApi.tasks().then(setRecent).catch((e: Error) => setRecentError(e.message));
  }, []);
  useEffect(loadRecent, [loadRecent]);

  // Follow the open task until it is done, waiting longer between polls.
  useEffect(() => {
    if (taskId === null) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const started = Date.now();
    let wait = POLL.first;
    let tries = 0;
    let errors = 0;
    const again = () => {
      timer = setTimeout(tick, wait);
      wait = Math.min(POLL.max, Math.round(wait * POLL.factor));
    };
    setTask(null);
    setTaskError(null);
    const tick = async () => {
      try {
        const t = await chatApi.task(taskId);
        if (!live) return;
        errors = 0;
        const { patient_id, start, end } = t.params;
        setForm((f) => (f.patientId === patient_id && f.start === start && f.end === end ? f : { ...f, patientId: patient_id, start, end }));
        if (DONE.includes(t.status)) {
          setTask(t);
          setWaiting(null);
          loadRecent();
          return;
        }
        setWaiting({ status: t.status, seconds: Math.round((Date.now() - started) / 1000) });
        if (++tries >= POLL.tries) {
          setWaiting(null);
          setTaskError('No answer yet. The question is still in the queue; open it again later from the list.');
          return;
        }
        again();
      } catch (e) {
        if (!live) return;
        // A dropped connection or a restarting API should not end the wait; a refusal or a lasting failure should.
        const transient = !(e instanceof ApiError) || e.status >= 500;
        if (transient && ++errors < POLL.errorsInARow) again();
        else setTaskError((e as Error).message);
      }
    };
    void tick();
    return () => { live = false; clearTimeout(timer); };
  }, [taskId, loadRecent]);

  const patient = directory?.patients.find((p) => p.patient_id === form.patientId);

  const choosePatient = (patientId: string) => {
    const p = directory?.patients.find((x) => x.patient_id === patientId);
    setForm((f) => ({
      ...f,
      patientId,
      end: p?.last_night ?? '',
      start: p?.last_night ? addDays(p.last_night, -6) : '',
    }));
  };

  const ask = async (event: React.FormEvent) => {
    event.preventDefault();
    const { patientId, start, end } = form;
    const text = form.text.trim();
    const problem = !patient ? 'Choose a patient.'
      : !start || !end ? 'Choose the first and the last night.'
      : start > end ? 'The first night is after the last one.'
      : daysBetween(start, end) + 1 > MAX_NIGHTS ? `Choose at most ${MAX_NIGHTS} nights.`
      : !text ? 'Write your question.' : null;
    setFormError(problem);
    if (problem) return;
    setSending(true);
    try {
      const created = await chatApi.ask({ text, patient_id: patientId, start, end });
      setNotice(created.notice);
      setParams({ task: String(created.task_id) });
    } catch (e) {
      setFormError(e instanceof ApiError ? e.message : `The question could not be sent: ${(e as Error).message}`);
    } finally {
      setSending(false);
    }
  };

  const open = (id: number) => {
    setNotice(null);
    setParams({ task: String(id) });
  };

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[20rem_minmax(0,1fr)] lg:items-start">
      <header className="lg:col-span-2">
        <h1 className="text-page-title">Ask about a patient</h1>
      </header>

      <aside className="grid gap-6 lg:sticky lg:top-24">
        <form onSubmit={ask} noValidate className="surface-card grid gap-3 p-4">
          <label className={labelClass}>
            Patient
            <select className={inputClass} value={form.patientId} onChange={(e) => choosePatient(e.target.value)} disabled={!directory}>
              <option value="">{directory ? 'Choose a patient' : 'Loading patients…'}</option>
              {directory?.patients.map((p) => (
                <option key={p.patient_id} value={p.patient_id} disabled={!p.last_night}>
                  {directory.name(p.patient_id)}{p.last_night ? '' : ' (no data yet)'}
                </option>
              ))}
            </select>
          </label>
          {patient?.last_night ? <p className={hintClass}>Data up to the night to {fmtDay(patient.last_night)}.</p> : null}
          <div className="grid grid-cols-2 gap-2">
            <label className={labelClass}>
              From
              <input type="date" className={inputClass} value={form.start} max={form.end || undefined}
                onChange={(e) => setForm({ ...form, start: e.target.value })} />
            </label>
            <label className={labelClass}>
              To
              <input type="date" className={inputClass} value={form.end} max={patient?.last_night ?? undefined}
                onChange={(e) => setForm({ ...form, end: e.target.value })} />
            </label>
          </div>
          <p className={hintClass}>Up to {MAX_NIGHTS} nights. A night is dated by the morning the patient woke up.</p>
          <label className={labelClass}>
            Question
            <textarea className="field-input min-h-24 w-full" maxLength={1000} value={form.text}
              placeholder="e.g. Is the resting heart rate going back to normal?"
              onChange={(e) => setForm({ ...form, text: e.target.value })} />
          </label>
          {formError ? <p role="alert" className="m-0 text-sm text-destructive">{formError}</p> : null}
          {loadError ? <p role="alert" className="m-0 text-sm text-destructive">The patient list could not be loaded: {loadError}</p> : null}
          <Button type="submit" disabled={sending || !directory}>
            {sending ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden /> : null}
            Send question
          </Button>
        </form>

        <details open className="surface-card group p-4">
          <summary className="cursor-pointer text-section-title text-base">Recent questions</summary>
          <RecentList tasks={recent} error={recentError} directory={directory} current={taskId} onOpen={open} />
        </details>
      </aside>

      <main aria-live="polite" className="min-w-0">
        {notice ? <StatusCallout tone="warning" message={notice} className="mb-4" /> : null}
        {taskError ? <StatusCallout tone="warning" message={taskError} /> : null}
        {waiting ? (
          <p className="flex items-center gap-2 text-muted-foreground">
            <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
            {waiting.status === 'processing'
              ? `Reading the data and writing the summary… ${waiting.seconds} s`
              : `In the queue… ${waiting.seconds} s`}
          </p>
        ) : null}
        {task && directory ? <Answer task={task} name={directory.name(task.params.patient_id)} /> : null}
        {taskId === null && !waiting ? (
          <div className="surface-subtle p-6 text-muted-foreground">
            Choose a patient and a range of nights, then ask your question. The answer starts with what the values show;
            the AI summary cites the values it uses.
          </div>
        ) : null}
      </main>
    </div>
  );
}

function RecentList({ tasks, error, directory, current, onOpen }: {
  tasks: TaskSummary[] | null; error: string | null; directory: Directory | null; current: number | null; onOpen: (id: number) => void;
}) {
  if (error) return <p className={cn(hintClass, 'mt-2')}>The list could not be loaded: {error}</p>;
  if (!tasks || !directory) return <p className={cn(hintClass, 'mt-2')}>Loading…</p>;
  if (!tasks.length) return <p className={cn(hintClass, 'mt-2')}>No questions yet.</p>;
  return (
    <ol aria-label="Recent questions" className="m-0 mt-2 grid list-none gap-0.5 p-0">
      {tasks.map((t) => {
        const p = t.params as { patient_id: string; start: string; end: string };
        const s = STATUS[t.status];
        return (
          <li key={t.task_id}>
            <button type="button" onClick={() => onOpen(t.task_id)} aria-current={t.task_id === current ? 'true' : undefined}
              className="grid w-full gap-0.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-muted aria-[current=true]:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <span className="flex items-center justify-between gap-2">
                <span className="font-medium">{directory.name(p.patient_id)}</span>
                <span className={cn(`v-${s.verdict}`, 'inline-flex items-center gap-1 text-xs')}>
                  <span className="verdict-glyph" aria-hidden="true" />{s.word}
                </span>
              </span>
              <span className="text-xs tabular-nums text-muted-foreground">
                {fmtDay(p.start)} – {fmtDay(p.end)}, asked {fmtDateTime(t.created_at)}
              </span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

function failure(task: ExplainTask): string {
  if (task.status === 'failed') return `No answer: ${task.error || 'the task failed'}. Ask again in a few minutes.`;
  if (task.status === 'expired') return 'No answer: the question waited too long in the queue. Ask again.';
  if (task.status === 'superseded') return 'This question was replaced by a newer one.';
  return 'No answer yet.';
}

function Answer({ task, name }: { task: ExplainTask; name: string }) {
  const out = task.output;
  const [cited, setCited] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const cite = (id: string) => {
    setCited(id);
    const target = root.current?.querySelector(`#ev-${CSS.escape(id)}`);
    target?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  };
  const facts: [string, string][] = [
    ['Nights', `${fmtDay(task.params.start)} – ${fmtDay(task.params.end)}`],
    ['Devices', out?.sources.length ? out.sources.map((s) => s.label).join(', ') : '–'],
    ['Data up to', out?.last_complete_night ? fmtDay(out.last_complete_night) : '–'],
    ['Nights with data', out ? `${out.days_with_data} of ${out.days}` : '–'],
    ['Asked', `${fmtDateTime(task.created_at)} by ${task.submitted_by}`],
  ];
  return (
    <div ref={root} className="grid gap-5">
      <section className="grid gap-2">
        <h2 className="text-section-title text-2xl">{name}</h2>
        <dl className="m-0 flex flex-wrap gap-x-7 gap-y-1 text-sm">
          {facts.map(([k, v]) => (
            <div key={k}><dt className="text-xs text-muted-foreground">{k}</dt><dd className="m-0 tabular-nums">{v}</dd></div>
          ))}
        </dl>
        {task.prompt ? <p className="m-0 max-w-[75ch] border-l-2 border-border pl-3 text-muted-foreground">{task.prompt}</p> : null}
      </section>

      {task.status !== 'finished' || !out ? (
        <StatusCallout tone="error" message={failure(task)} />
      ) : (
        <Finished out={out} cited={cited} onCite={cite} />
      )}
    </div>
  );
}

function Finished({ out, cited, onCite }: { out: ExplainOutput; cited: string | null; onCite: (id: string) => void }) {
  const headline = explainHeadline(out);
  const context = out.evidence.filter((e) => e.kind === 'context').map(contextEntry);
  const baselineFor = (signal: string, day: string) => {
    const metric = ({ hr: 'rhr', resp_rate: 'resp_rate', spo2: 'spo2', hrv_rmssd: 'hrv_rmssd' } as Record<string, string>)[signal];
    return out.metrics.find((m) => m.metric === metric)?.days.find((d) => d.day === day)?.baseline ?? null;
  };
  return (
    <>
      <p data-testid="headline" className={cn('m-0 rounded-r-lg bg-muted/40 px-4 py-3 text-lg font-medium leading-snug', `headline-${headline.tone}`)}>
        {headline.text}
      </p>
      {out.note ? <p className="m-0 text-muted-foreground">{out.note}</p> : null}
      {out.summary ? <AiSummary out={out} onCite={onCite} /> : null}

      <section className="grid gap-3">
        <h3 className="text-section-title text-lg">Measured values</h3>
        <VerdictLegend note="Compared with the patient's own baseline from earlier nights." />
        <ObservationTable metrics={out.metrics} days={dayRange(out.start, out.end)} sources={out.sources} cited={cited} />
      </section>

      {out.excerpts.length ? (
        <details open className="grid gap-3">
          <summary className="cursor-pointer text-section-title text-lg">During sleep, every 5 minutes</summary>
          <p className={cn(hintClass, 'mb-2')}>Line: mean of each 5 minutes; band: lowest to highest reading; dashed: baseline.</p>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {out.excerpts.map((e) => (
              <div key={e.evidence_id} data-cited={cited === e.evidence_id ? 'true' : undefined} className="cited-target rounded-lg">
                <SeriesChart excerpt={e} timeZone={out.timezone} baseline={baselineFor(e.signal, e.day)} />
              </div>
            ))}
          </div>
        </details>
      ) : null}

      {context.length ? (
        <section className="grid gap-2">
          <h3 className="text-section-title text-lg">Documented context</h3>
          <ul className="m-0 grid list-none gap-1 p-0 text-sm">
            {context.map((c) => (
              <li key={c.id} id={`ev-${c.id}`} data-cited={cited === c.id ? 'true' : undefined} className="cited-target max-w-[90ch] rounded-md px-1">
                <span className="text-muted-foreground">{c.standing || !c.day ? `Known ${c.kind}` : `${fmtShortDay(c.day)}, ${c.kind}`}: </span>
                {c.text}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}
