// Shift handover: the latest report of every active watch rule, patients who need attention first, and the
// notifications sent.
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { schedulerApi } from '../api';
import { ClinicalTabs } from '../components/ClinicalTabs';
import { ShiftReport } from '../components/ShiftReport';
import { VerdictChip } from '../components/Verdict';
import { fmtDateTime, fmtShortDay } from '../lib/format';
import { reasonLine } from '../lib/reasons';
import { usePatients } from '../lib/usePatients';
import type { Notification, Report, Rule } from '../types';
import '../clinical.css';

type Latest = { rule: Rule; report: Report | undefined };

export function HandoverPage() {
  const { directory, error: patientsError } = usePatients(schedulerApi.patients);
  const [latest, setLatest] = useState<Latest[] | null>(null);
  const [sent, setSent] = useState<Notification[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    (async () => {
      const rules = (await schedulerApi.rules()).filter((r) => r.status === 'active');
      const reports = await Promise.all(rules.map((r) => schedulerApi.reports(r.rule_id, 1)));
      const notifications = await schedulerApi.notifications(20);
      if (!live) return;
      setLatest(rules.map((rule, i) => ({ rule, report: reports[i][0] })));
      setSent(notifications);
    })().catch((e: Error) => live && setError(e.message));
    return () => { live = false; };
  }, []);

  const failed = error ?? patientsError;
  return (
    <div>
      <ClinicalTabs title="Shift handover" />
      {failed ? <StatusCallout tone="error" message={`The handover could not be loaded: ${failed}`} /> : null}
      {!failed && (!latest || !directory) ? <p className="text-muted-foreground">Loading the latest reports…</p> : null}
      {latest && directory ? (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
          {!latest.length ? (
            <div className="surface-subtle p-6 text-muted-foreground">
              No active watch rule. <Link className="text-primary underline-offset-4 hover:underline" to="/clinical/rules?rule=new">Create one</Link> and activate it to get a report before each shift.
            </div>
          ) : null}
          {latest.map(({ rule, report }) => report
            ? <ShiftReport key={rule.rule_id} report={report} rule={rule} directory={directory} />
            : (
              <section key={rule.rule_id} className="surface-card p-4">
                <h2 className="text-section-title">{rule.name}</h2>
                <p className="m-0 mt-2 text-muted-foreground">No report yet; the first one comes before the next shift.</p>
              </section>
            ))}

          <section aria-label="Notifications sent" className="surface-card grid grid-cols-[minmax(0,1fr)] gap-3 p-4">
            <h2 className="text-section-title">Notifications sent <span className="text-sm font-normal text-muted-foreground">· the latest 20</span></h2>
            {!sent?.length ? <p className="m-0 text-muted-foreground">None yet.</p> : (
              <div className="overflow-x-auto">
                <table className="table-grid min-w-[40rem]">
                  <thead className="table-head">
                    <tr>{['Sent', 'Patient', 'Night', 'Finding'].map((h) => <th key={h} scope="col" className="px-3 py-2">{h}</th>)}</tr>
                  </thead>
                  <tbody>
                    {sent.map((n) => (
                      <tr key={n.notification_id} className="table-row align-top">
                        <td className="whitespace-nowrap px-3 py-2 tabular-nums">{fmtDateTime(n.created_at)}</td>
                        <td className="whitespace-nowrap px-3 py-2">{directory.name(n.patient_id)}</td>
                        <td className="whitespace-nowrap px-3 py-2 tabular-nums">{fmtShortDay(n.night_date)}</td>
                        <td className="px-3 py-2">
                          <VerdictChip verdict={n.verdict} />
                          <ul className="m-0 mt-1 grid list-none gap-0.5 p-0 text-sm">
                            {n.reasons.map((r) => <li key={r.text}>{reasonLine(r)}</li>)}
                          </ul>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      ) : null}
    </div>
  );
}
