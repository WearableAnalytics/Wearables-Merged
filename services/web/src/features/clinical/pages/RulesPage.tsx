// Watch rules: list, detail (state, actions, report history) and the editor. The open rule is in the URL:
// ?rule=<id>, ?rule=<id>&edit=1 or ?rule=new.
import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { cn } from '@/lib/utils';
import { schedulerApi, type RuleAction } from '../api';
import { ClinicalTabs } from '../components/ClinicalTabs';
import { RuleEditor } from '../components/RuleEditor';
import { ShiftReport } from '../components/ShiftReport';
import { fmtDateTime } from '../lib/format';
import { usePatients } from '../lib/usePatients';
import { VERDICTS, VERDICT_ORDER } from '../lib/vocabulary';
import type { Cohort, Report, Rule, RuleDetail, RuleEvent, RuleSpec, RuleStatus, TaskStatus } from '../types';
import '../clinical.css';

const MUTE_HOURS = 8;
const FINISHED: TaskStatus[] = ['finished', 'failed', 'expired', 'superseded'];
const FOLLOW = { first: 1000, factor: 1.6, max: 8000, tries: 30 };
const STATUS_WORD: Record<RuleStatus, string> = { draft: 'Draft', active: 'Active', paused: 'Paused', archived: 'Archived' };
const DONE: Record<RuleAction, string> = { activate: 'Rule activated.', pause: 'Rule paused.', archive: 'Rule archived.' };

/** Now plus the mute period, to the minute. */
function muteUntil(): string {
  const until = new Date(Date.now() + MUTE_HOURS * 3_600_000);
  until.setUTCSeconds(0, 0);
  return until.toISOString();
}

type Message = { tone: 'success' | 'error'; text: string } | null;

const EVENT_WORD: Record<RuleEvent['action'], string> = {
  draft: 'Back to draft', active: 'Activated', paused: 'Paused', archived: 'Archived',
  mute: 'Muted', unmute: 'Unmuted', run_now: 'Ran a report by hand',
};

function eventLine(e: RuleEvent, tz?: string): string {
  const what = e.action === 'mute' && e.detail.until ? `Muted until ${fmtDateTime(e.detail.until, tz)}` : EVENT_WORD[e.action] ?? e.action;
  return `${what} · ${e.actor} · ${fmtDateTime(e.at, tz)}`;
}

export function RulesPage() {
  const { directory } = usePatients(schedulerApi.patients);
  const [params, setParams] = useSearchParams();
  const selected = params.get('rule');
  const editing = selected === 'new' || params.get('edit') === '1';
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [cohorts, setCohorts] = useState<Cohort[] | null>(null);
  const [loaded, setRule] = useState<RuleDetail | null>(null);
  const [reports, setReports] = useState<Report[]>([]);
  const [shown, setShown] = useState<Report | null>(null);
  const [message, setMessage] = useState<Message>(null);
  const [version, setVersion] = useState(0);
  const [events, setEvents] = useState<RuleEvent[] | null>(null);
  const [eventsError, setEventsError] = useState<string | null>(null);
  const [following, setFollowing] = useState<{ ruleId: number; taskId: number } | null>(null);

  const refresh = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    schedulerApi.rules().then(setRules).catch((e: Error) => setMessage({ tone: 'error', text: e.message }));
    schedulerApi.cohorts().then(setCohorts)
      .catch((e: Error) => setMessage({ tone: 'error', text: `Patient groups could not be loaded: ${e.message}` }));
  }, [version]);

  useEffect(() => {
    if (!selected || selected === 'new') return;
    let live = true;
    Promise.all([schedulerApi.rule(Number(selected)), schedulerApi.reports(Number(selected), 20)])
      .then(([r, h]) => { if (live) { setRule(r); setReports(h); setShown(h[0] ?? null); } })
      .catch((e: Error) => live && setMessage({ tone: 'error', text: e.message }));
    return () => { live = false; };
  }, [selected, version]);

  const run = async (work: () => Promise<unknown>, done: string) => {
    try {
      await work();
      setMessage({ tone: 'success', text: done });
      refresh();
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message });
    }
  };

  useEffect(() => {
    if (!selected || selected === 'new') return;
    let live = true;
    setEvents(null);
    setEventsError(null);
    schedulerApi.events(Number(selected))
      .then((e) => live && setEvents(e))
      .catch((e: Error) => live && setEventsError(e.message));
    return () => { live = false; };
  }, [selected, version]);

  // After "Run now": reload the history until the new review is done, then show it.
  useEffect(() => {
    if (!following || String(following.ruleId) !== selected) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    let wait = FOLLOW.first;
    let tries = 0;
    const tick = async () => {
      const history = await schedulerApi.reports(following.ruleId, 20).catch(() => null);
      if (!live) return;
      const report = history?.find((r) => r.task_id === following.taskId);
      if (history) setReports(history);
      if (report && FINISHED.includes(report.status)) {
        setShown(report);
        setFollowing(null);
        setMessage(report.status === 'finished'
          ? { tone: 'success', text: 'The review is done.' }
          : { tone: 'error', text: `The review did not finish (${report.status}).` });
        return;
      }
      if (++tries >= FOLLOW.tries) {
        setFollowing(null);
        return;
      }
      timer = setTimeout(tick, wait);
      wait = Math.min(FOLLOW.max, Math.round(wait * FOLLOW.factor));
    };
    timer = setTimeout(tick, wait);
    return () => { live = false; clearTimeout(timer); };
  }, [following, selected]);

  const runNow = async (ruleId: number) => {
    try {
      const { task_id } = await schedulerApi.runNow(ruleId);
      setMessage({ tone: 'success', text: 'Review started. It opens here when it is done.' });
      setFollowing({ ruleId, taskId: task_id });
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message });
    }
  };

  const save = async (spec: RuleSpec) => {
    if (rule && selected !== 'new') {
      const saved = await schedulerApi.saveRule(rule.rule_id, spec);
      setMessage({ tone: 'success', text: `Saved as version ${saved.version}.` });
      setParams({ rule: String(rule.rule_id) });
    } else {
      const created = await schedulerApi.createRule(spec);
      setMessage({ tone: 'success', text: 'Rule created as a draft. Activate it to get a report before each shift.' });
      setParams({ rule: String(created.rule_id) });
    }
    refresh();
  };

  // The loaded rule counts only while it is the one in the URL.
  const rule = loaded && String(loaded.rule_id) === selected ? loaded : null;
  const tz = rule?.spec.schedule.timezone;
  const cohort = cohorts?.find((c) => c.cohort_id === rule?.cohort_id);

  return (
    <div>
      <ClinicalTabs title="Watch rules" />
      {message ? (
        <div role="status" className="mb-4">
          <StatusCallout tone={message.tone} message={message.text} />
        </div>
      ) : null}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[18rem_minmax(0,1fr)] lg:items-start">
        <aside className="surface-card grid gap-2 p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-section-title text-base">Rules</h2>
            <Button size="sm" variant="outline" onClick={() => setParams({ rule: 'new' })}>New rule</Button>
          </div>
          {!rules ? <p className="m-0 text-sm text-muted-foreground">Loading…</p> : !rules.length ? <p className="m-0 text-sm text-muted-foreground">No rules yet.</p> : (
            <ol className="m-0 grid list-none gap-0.5 p-0">
              {rules.map((r) => (
                <li key={r.rule_id}>
                  <button type="button" aria-current={String(r.rule_id) === selected ? 'true' : undefined} onClick={() => setParams({ rule: String(r.rule_id) })}
                    className="grid w-full gap-0.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-muted aria-[current=true]:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                    <span className="font-medium">{r.name}</span>
                    <span className="text-xs text-muted-foreground">{STATUS_WORD[r.status]} · version {r.current_version}</span>
                  </button>
                </li>
              ))}
            </ol>
          )}
        </aside>

        <main className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-6">
          {editing && !cohorts ? (
            <p className="m-0 text-muted-foreground">Loading…</p>
          ) : editing && cohorts && !cohorts.length ? (
            <div className="surface-subtle p-6 text-muted-foreground">
              A rule watches a patient group. <Link className="text-primary underline-offset-4 hover:underline" to="/clinical/groups">Create a group</Link> first.
            </div>
          ) : editing && cohorts ? (
            <RuleEditor key={selected} rule={selected === 'new' ? null : rule} cohorts={cohorts} onSave={save}
              onCancel={() => setParams(rule && selected !== 'new' ? { rule: String(rule.rule_id) } : {})} />
          ) : rule ? (
            <>
              <section className="surface-card grid gap-4 p-4">
                <h2 className="text-section-title">{rule.name}</h2>
                <ul aria-label="Rule facts" className="m-0 flex list-none flex-wrap gap-x-7 gap-y-2 p-0 text-sm">
                  {([
                    ['Status', STATUS_WORD[rule.status]],
                    ['Version', String(rule.current_version)],
                    ['Patient group', cohort ? `${cohort.name} (${cohort.patient_ids.length} patients)` : '–'],
                    ['Next report', fmtDateTime(rule.next_slot_at, tz)],
                    ['Muted until', fmtDateTime(rule.muted_until, tz)],
                  ] as const).map(([k, v]) => (
                    <li key={k}><span className="block text-xs text-muted-foreground">{k}</span><span className="tabular-nums">{v}</span></li>
                  ))}
                </ul>
                <div className="flex flex-wrap gap-2">
                  {rule.status !== 'active' && rule.status !== 'archived' ? (
                    <Button size="sm" onClick={() => run(() => schedulerApi.act(rule.rule_id, 'activate'), DONE.activate)}>Activate</Button>
                  ) : null}
                  {rule.status === 'active' ? (
                    <>
                      <Button size="sm" variant="outline" onClick={() => run(() => schedulerApi.act(rule.rule_id, 'pause'), DONE.pause)}>Pause</Button>
                      <Button size="sm" variant="outline"
                        onClick={() => run(() => schedulerApi.mute(rule.rule_id, muteUntil()), `Rule muted for ${MUTE_HOURS} hours.`)}>
                        Mute for {MUTE_HOURS} hours
                      </Button>
                    </>
                  ) : null}
                  <Button size="sm" variant="outline"
                    onClick={() => void runNow(rule.rule_id)}>
                    Run now (report only)
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => setParams({ rule: String(rule.rule_id), edit: '1' })}>Edit</Button>
                  {rule.status !== 'archived' ? (
                    <Button size="sm" variant="ghost" onClick={() => run(() => schedulerApi.act(rule.rule_id, 'archive'), DONE.archive)}>Archive</Button>
                  ) : null}
                </div>
              </section>

              <section className="surface-card grid gap-2 p-4">
                <h2 className="text-section-title text-base">Changes</h2>
                {eventsError ? <p className="m-0 text-sm text-destructive">Changes could not be loaded: {eventsError}</p>
                  : !events ? <p className="m-0 text-sm text-muted-foreground">Loading…</p>
                  : !events.length ? <p className="m-0 text-sm text-muted-foreground">No changes yet.</p> : (
                    <ol aria-label="Changes" className="m-0 grid list-none gap-1 p-0 text-sm tabular-nums">
                      {[...events].reverse().map((e, i) => <li key={`${e.at}-${i}`}>{eventLine(e, tz)}</li>)}
                    </ol>
                  )}
              </section>

              <section className="surface-card grid gap-2 p-4">
                <h2 className="text-section-title text-base">Report history</h2>
                {!reports.length ? <p className="m-0 text-sm text-muted-foreground">No reports yet.</p> : (
                  <ol className="m-0 grid list-none gap-0.5 p-0">
                    {reports.map((r) => (
                      <li key={r.task_id}>
                        <button type="button" aria-current={shown?.task_id === r.task_id ? 'true' : undefined} onClick={() => setShown(r)}
                          className={cn('grid w-full gap-0.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-muted aria-[current=true]:bg-muted',
                            'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring')}>
                          <span className="tabular-nums">{fmtDateTime(r.params.slot_at, tz)}{r.trigger === 'chat' ? ' · run by hand' : ''}</span>
                          <span className="text-xs text-muted-foreground">
                            {r.output ? VERDICT_ORDER.map((v) => `${r.output!.counts[v]} ${VERDICTS[v].label.toLowerCase()}`).join(' · ') : r.status}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ol>
                )}
              </section>

              {shown && directory ? <ShiftReport report={shown} rule={rule} directory={directory} /> : null}
            </>
          ) : (
            <div className="surface-subtle p-6 text-muted-foreground">Choose a rule, or create a new one.</div>
          )}
        </main>
      </div>
    </div>
  );
}
