import { useEffect, useState } from 'react';
import type { Patient } from '../types';

export type Directory = { patients: Patient[]; name: (id: string) => string };

const fallback = (id: string) => `Patient ${id.slice(0, 8)}`;

/** Patient names come from the API only; nothing here knows a patient. */
export function usePatients(load: () => Promise<Patient[]>): { directory: Directory | null; error: string | null } {
  const [patients, setPatients] = useState<Patient[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    load().then((p) => live && setPatients(p)).catch((e: Error) => live && setError(e.message));
    return () => { live = false; };
  }, [load]);
  if (!patients) return { directory: null, error };
  const names = new Map(patients.map((p) => [p.patient_id, p.display_name || fallback(p.patient_id)]));
  return { directory: { patients, name: (id) => names.get(id) ?? fallback(id) }, error };
}
