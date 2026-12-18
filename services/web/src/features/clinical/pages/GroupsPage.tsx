// Patient groups: the cohorts watch rules apply to.
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { schedulerApi } from '../api';
import { ClinicalTabs } from '../components/ClinicalTabs';
import { inputClass, labelClass } from '../components/fields';
import { usePatients } from '../lib/usePatients';
import type { Cohort } from '../types';

export function GroupsPage() {
  const { directory, error: loadError } = usePatients(schedulerApi.patients);
  const [cohorts, setCohorts] = useState<Cohort[] | null>(null);
  const [name, setName] = useState('');
  const [chosen, setChosen] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<string | null>(null);

  useEffect(() => {
    schedulerApi.cohorts().then(setCohorts).catch((e: Error) => setError(e.message));
  }, []);

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    const problem = !name.trim() ? 'Give the group a name.' : !chosen.length ? 'Choose at least one patient.' : null;
    setError(problem);
    if (problem) return;
    try {
      const cohort = await schedulerApi.createCohort({ name: name.trim(), patient_ids: chosen });
      setCohorts((c) => [...(c ?? []), cohort]);
      setCreated(`Group ${cohort.name} created.`);
      setName('');
      setChosen([]);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div>
      <ClinicalTabs title="Patient groups" />
      {created ? <div role="status" className="mb-4"><StatusCallout tone="success" message={created} /></div> : null}
      {loadError ? <StatusCallout tone="error" message={`The patient list could not be loaded: ${loadError}`} className="mb-4" /> : null}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[20rem_minmax(0,1fr)] lg:items-start">
        <form aria-label="New patient group" onSubmit={create} noValidate className="surface-card grid gap-3 p-4">
          <h2 className="text-section-title text-base">New patient group</h2>
          <label className={labelClass}>Name
            <input className={inputClass} maxLength={200} value={name} placeholder="e.g. Ward 3B, night shift" onChange={(e) => setName(e.target.value)} />
          </label>
          <fieldset className="grid max-h-80 gap-1 overflow-auto rounded-xl border border-border p-3">
            <legend className="px-1 text-sm font-semibold">Patients</legend>
            {directory?.patients.map((p) => (
              <label key={p.patient_id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={chosen.includes(p.patient_id)}
                  onChange={(e) => setChosen(e.target.checked ? [...chosen, p.patient_id] : chosen.filter((x) => x !== p.patient_id))} />
                {directory.name(p.patient_id)}
                {p.last_night ? null : <span className="text-xs text-muted-foreground">(no data yet)</span>}
              </label>
            ))}
          </fieldset>
          {error ? <p role="alert" className="m-0 text-sm text-destructive">{error}</p> : null}
          <Button type="submit">Create group</Button>
        </form>

        <section className="surface-card grid gap-3 p-4">
          <h2 className="text-section-title text-base">Groups</h2>
          {!cohorts || !directory ? <p className="m-0 text-sm text-muted-foreground">Loading…</p> : !cohorts.length ? (
            <p className="m-0 text-sm text-muted-foreground">No groups yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="table-grid">
                <thead className="table-head">
                  <tr>{['Group', 'Owner', 'Patients'].map((h) => <th key={h} scope="col" className="px-3 py-2">{h}</th>)}</tr>
                </thead>
                <tbody>
                  {cohorts.map((c) => (
                    <tr key={c.cohort_id} className="table-row align-top">
                      <td className="px-3 py-2 font-medium">{c.name}</td>
                      <td className="px-3 py-2 text-muted-foreground">{c.owner}</td>
                      <td className="px-3 py-2">{c.patient_ids.map((id) => directory.name(id)).join(', ')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
