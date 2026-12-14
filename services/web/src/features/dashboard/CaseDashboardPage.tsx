import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { API_BASE_PATH, defaultApi } from '@/api/defaultApi';
import type { Case, Patient } from '@/api/openapi-client';
import { ResponseError } from '@/api/openapi-client/runtime';
import { appRuntimeConfig } from '@/config/runtimeConfig';
import { formatDateDayMonthYear } from '@/lib/date';
import { useMessageToast } from '@/lib/toast';
import { PatientDashboard, type PatientSidebarMeta } from './PatientDashboard';
import { fetchCaseTelemetry, fetchLatestCaseTelemetryTimestamp } from './telemetryAdapter';
import type { DashboardPayload } from './types';

const GENERAL_GRAFANA_UID = 'wearables-health-real';

function normalizeStatus(status: string | undefined): PatientSidebarMeta['status'] {
  const s = (status ?? '').toLowerCase();
  if (s === 'paused') return 'paused';
  if (s === 'completed' || s === 'closed' || s === 'inactive') return 'completed';
  return 'active';
}

function extractUuidV7Date(uuid: string | undefined): Date | null {
  if (!uuid) return null;
  const hex = uuid.replace(/-/g, '');
  if (hex.length !== 32 || hex[12] !== '7') return null;
  const ms = Number.parseInt(hex.slice(0, 12), 16);
  if (!Number.isFinite(ms) || ms <= 0) return null;
  const date = new Date(ms);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function CaseDashboardPage() {
  const { caseId } = useParams();
  return <CaseDashboard key={caseId} caseId={caseId} />;
}

// A case change must discard the previous case's measurements and comparison.
function CaseDashboard({ caseId }: { caseId?: string }) {
  const [caseData, setCaseData] = useState<Case | null>(null);
  const [patient, setPatient] = useState<Patient | null>(null);
  const [telemetry, setTelemetry] = useState<{ request: string; data: DashboardPayload } | null>(null);
  const [loadingCase, setLoadingCase] = useState(true);
  const [loadingTelemetry, setLoadingTelemetry] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [telemetryError, setTelemetryError] = useState<string | null>(null);
  const [rangeDays, setRangeDays] = useState<number>(7);
  const [customRange, setCustomRange] = useState<{ start: Date; end: Date } | null>(null);
  const [jumpingToLatest, setJumpingToLatest] = useState<boolean>(false);
  const [latestNotice, setLatestNotice] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState<number>(0);
  const request = JSON.stringify([rangeDays, customRange, refreshTick]);
  const [notes, setNotes] = useState<string>('');

  useMessageToast('error', 'case-dashboard-error', error);
  useMessageToast('error', 'case-dashboard-telemetry-error', telemetryError);
  useMessageToast('info', 'case-dashboard-latest-info', latestNotice);

  useEffect(() => {
    let cancelled = false;

    const loadCase = async () => {
      if (!caseId) {
        setError('No case ID provided.');
        setLoadingCase(false);
        return;
      }

      setLoadingCase(true);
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
        if (!cancelled) setLoadingCase(false);
      }
    };

    void loadCase();
    return () => {
      cancelled = true;
    };
  }, [caseId]);

  useEffect(() => {
    const activeCaseId = caseData?.caseId;
    const patientId = caseData?.patientId;
    if (!activeCaseId || !patientId) return;

    const controller = new AbortController();
    setLoadingTelemetry(true);
    setTelemetryError(null);

    void fetchCaseTelemetry(API_BASE_PATH, activeCaseId, patientId, rangeDays, controller.signal, customRange)
      .then((payload) => {
        if (!controller.signal.aborted) {
          setTelemetry({ request, data: payload });
        }
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setTelemetryError(err instanceof Error ? err.message : 'Unable to load telemetry data.');
        setTelemetry(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingTelemetry(false);
        }
      });

    return () => controller.abort();
  }, [caseData?.caseId, caseData?.patientId, rangeDays, customRange, request]);

  const handleJumpToLatest = async () => {
    const activeCaseId = caseData?.caseId;
    if (!activeCaseId || jumpingToLatest) return;
    setJumpingToLatest(true);
    setLatestNotice(null);
    setTelemetryError(null);
    try {
      const latestIso = await fetchLatestCaseTelemetryTimestamp(API_BASE_PATH, activeCaseId, caseData.patientId);
      if (!latestIso) {
        setLatestNotice('No readings in the last 30 days. Use Custom to check older dates.');
        return;
      }
      const latestMs = new Date(latestIso).getTime();
      if (Number.isNaN(latestMs)) {
        setLatestNotice('No readings in the last 30 days. Use Custom to check older dates.');
        return;
      }
      return latestMs;
    } catch (err) {
      setTelemetryError(err instanceof Error ? err.message : 'Unable to locate latest telemetry.');
    } finally {
      setJumpingToLatest(false);
    }
  };

  if (loadingCase) {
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
  const createdDate = extractUuidV7Date(caseData.caseId);
  const patientMeta: PatientSidebarMeta = {
    patientId: caseData.patientId,
    firstName: patient?.firstName ?? 'Unknown',
    lastName: patient?.lastName ?? '',
    birthDate: patient?.birthDate ? formatDateDayMonthYear(patient.birthDate) : 'Unknown',
    caseId: caseData.caseId,
    caseToken: caseToken || caseData.caseId,
    status: normalizeStatus(caseData.status),
    enrolledSince: createdDate ? formatDateDayMonthYear(createdDate) : undefined,
    notes: notes || undefined,
  };

  const grafanaUrl = caseToken
    ? `${appRuntimeConfig.grafanaProxyUrl}/embed?deviceId=${encodeURIComponent(caseToken)}&dashboardUid=${GENERAL_GRAFANA_UID}`
    : undefined;

  const dashboardData: DashboardPayload = telemetry?.request === request ? telemetry.data : {
    patientId: caseData.patientId,
    rangeDays,
    generatedAt: new Date().toISOString(),
    sources: [],
    series: [],
  };

  return (
    <div className="space-y-3">
      {loadingTelemetry ? (
        <div className="rounded-lg border border-border bg-muted/30 px-3 py-1.5 text-xs text-muted-foreground">
          Loading telemetry measurements...
        </div>
      ) : null}
      {telemetryError ? (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {telemetryError}
        </div>
      ) : null}
      <PatientDashboard
        data={dashboardData}
        onLoadHistory={([start, end], signal) =>
          fetchCaseTelemetry(API_BASE_PATH, caseData.caseId, caseData.patientId, 14, signal, {
            start: new Date(start), end: new Date(end),
          })
        }
        patientMeta={patientMeta}
        rangeDays={rangeDays}
        onRangeDaysChange={setRangeDays}
        pending={loadingTelemetry || telemetry?.request !== request}
        onCustomRangeChange={setCustomRange}
        onJumpToLatest={handleJumpToLatest}
        jumpingToLatest={jumpingToLatest}
        onRefresh={() => setRefreshTick((t) => t + 1)}
        onSaveNotes={setNotes}
        grafanaUrl={grafanaUrl}
      />
    </div>
  );
}
