import { useEffect, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { defaultApi } from '@/api/defaultApi';
import type { Case, Patient } from '@/api/openapi-client';
import { ResponseError } from '@/api/openapi-client/runtime';
import { appRuntimeConfig } from '@/config/runtimeConfig';
import { formatDateDayMonthYear } from '@/lib/date';
import { useMessageToast } from '@/lib/toast';
import { PatientDashboard, type PatientSidebarMeta } from './PatientDashboard';
import { generateSimulatedDashboard } from './mockSimulator';

const GENERAL_GRAFANA_UID = 'wearables-health-real';

function normalizeStatus(status: string | undefined): PatientSidebarMeta['status'] {
  const s = (status ?? '').toLowerCase();
  if (s === 'paused') return 'paused';
  if (s === 'completed' || s === 'closed' || s === 'inactive') return 'completed';
  return 'active';
}

export function CaseDashboardPage() {
  const { caseId } = useParams();
  const [caseData, setCaseData] = useState<Case | null>(null);
  const [patient, setPatient] = useState<Patient | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [rangeDays, setRangeDays] = useState<number>(7);
  const [refreshTick, setRefreshTick] = useState<number>(0);
  const [notes, setNotes] = useState<string>('');

  useMessageToast('error', 'case-dashboard-error', error);

  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      if (!caseId) {
        setError('No case ID provided.');
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);

      try {
        const caseRes = await defaultApi.casesCaseIdGetRaw({ caseId });
        const loadedCase = await caseRes.value();
        const patientRes = await defaultApi.patientsPatientIdGetRaw({
          patientId: loadedCase.patientId,
        });
        const loadedPatient = await patientRes.value();

        if (cancelled) return;
        setCaseData(loadedCase);
        setPatient(loadedPatient);
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ResponseError && err.response.status === 404) {
          setError('Case not found.');
        } else {
          setError(err instanceof Error ? err.message : 'Unable to load case.');
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [caseId]);

  const data = useMemo(
    () => generateSimulatedDashboard('multi', rangeDays),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [rangeDays, refreshTick],
  );

  if (loading) {
    return (
      <div className="surface-card p-6 text-sm text-muted-foreground">
        Loading patient dashboard...
      </div>
    );
  }

  if (error || !caseData) {
    return (
      <div className="surface-card p-6 text-sm text-destructive">
        {error ?? 'Case could not be loaded.'}
      </div>
    );
  }

  const caseToken = caseData.caseToken?.trim() ?? '';
  const patientMeta: PatientSidebarMeta = {
    patientId: caseData.patientId,
    firstName: patient?.firstName ?? 'Unknown',
    lastName: patient?.lastName ?? '',
    birthDate: patient?.birthDate ? formatDateDayMonthYear(patient.birthDate) : 'Unknown',
    caseId: caseData.caseId,
    caseToken: caseToken || caseData.caseId,
    status: normalizeStatus(caseData.status),
    notes: notes || undefined,
  };

  const grafanaUrl = caseToken
    ? `${appRuntimeConfig.grafanaProxyUrl}/embed?deviceId=${encodeURIComponent(caseToken)}&dashboardUid=${GENERAL_GRAFANA_UID}`
    : undefined;

  return (
    <PatientDashboard
      data={data}
      patientMeta={patientMeta}
      rangeDays={rangeDays}
      onRangeDaysChange={setRangeDays}
      onRefresh={() => setRefreshTick((t) => t + 1)}
      onSaveNotes={setNotes}
      grafanaUrl={grafanaUrl}
    />
  );
}
