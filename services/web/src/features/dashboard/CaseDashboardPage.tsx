import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { API_BASE_PATH, defaultApi } from '@/api/defaultApi';
import type { Case, Patient } from '@/api/openapi-client';
import { ResponseError } from '@/api/openapi-client/runtime';
import { appRuntimeConfig } from '@/config/runtimeConfig';
import { formatDateDayMonthYear } from '@/lib/date';
import { usePageLoading } from '@/lib/pageLoading';
import { useMessageToast } from '@/lib/toast';
import { AnalysisButtons } from '@/features/plugins/AnalysisButtons';
import { PatientDashboard, type PatientSidebarMeta } from './PatientDashboard';
import { WearableLoadingStatus } from './components/WearableLoadingStatus';
import {
  loadCaseCustomRange,
  loadSessionValue,
  saveCaseCustomRange,
  saveSessionValue,
} from './dashboardSession';
import {
  clearCaseTelemetryCache,
  fetchCaseConnections,
  fetchCaseTelemetry,
  fetchHighResZoomSlice,
  fetchLatestCaseTelemetryTimestamp,
  getLatestCachedTelemetryMs,
  invalidateCaseTelemetryRange,
  mergeCloudConnectionsIntoSources,
  type TelemetryProgressInfo,
} from './telemetryAdapter';
import type { CloudConnectionInfo, DashboardPayload } from './types';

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
  const [caseData, setCaseData] = useState<Case | null>(null);
  const [patient, setPatient] = useState<Patient | null>(null);
  const [telemetry, setTelemetry] = useState<DashboardPayload | null>(null);
  const [cloudConnections, setCloudConnections] = useState<CloudConnectionInfo[]>([]);
  const [loadingCase, setLoadingCase] = useState(true);
  const [loadingTelemetry, setLoadingTelemetry] = useState(false);
  const [telemetryProgress, setTelemetryProgress] = useState<TelemetryProgressInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [telemetryError, setTelemetryError] = useState<string | null>(null);
  const [rangeDays, setRangeDays] = useState<number>(() =>
    loadSessionValue<number>('wearables.dashboard.rangeDays', 7),
  );
  const [customRange, setCustomRange] = useState<{ start: Date; end: Date } | null>(() =>
    loadCaseCustomRange(caseId),
  );
  const [jumpingToLatest, setJumpingToLatest] = useState<boolean>(false);
  const [liveMode, setLiveMode] = useState<boolean>(false);
  const [fullResolution, setFullResolution] = useState<boolean>(() =>
    loadSessionValue<boolean>('wearables.dashboard.fullResolution', false),
  );
  const [latestNotice, setLatestNotice] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState<number>(0);
  const [notes, setNotes] = useState<string>('');
  const zoomAbortRef = useRef<AbortController | null>(null);
  const customRangeRef = useRef(customRange);
  customRangeRef.current = customRange;

  useMessageToast('error', 'case-dashboard-error', error);
  useMessageToast('error', 'case-dashboard-telemetry-error', telemetryError);
  useMessageToast('info', 'case-dashboard-latest-info', latestNotice);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.rangeDays', rangeDays);
  }, [rangeDays]);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.fullResolution', fullResolution);
  }, [fullResolution]);

  useEffect(() => {
    saveCaseCustomRange(caseId, customRange);
  }, [caseId, customRange]);

  useEffect(() => {
    setCustomRange(loadCaseCustomRange(caseId));
  }, [caseId]);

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
    setTelemetryProgress(null);
    setTelemetryError(null);

    void fetchCaseTelemetry(
      activeCaseId,
      patientId,
      rangeDays,
      controller.signal,
      customRange,
      (partialPayload, progress) => {
        if (!controller.signal.aborted) {
          setTelemetry(partialPayload);
          setTelemetryProgress(progress);
        }
      },
      fullResolution,
      liveMode || refreshTick > 0,
    )
      .then((payload) => {
        if (!controller.signal.aborted) {
          setTelemetry(payload);
        }
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setTelemetryError(err instanceof Error ? err.message : 'Unable to load wearable data.');
        setTelemetry((prev) =>
          prev ?? {
            patientId,
            rangeDays,
            generatedAt: new Date().toISOString(),
            sources: [],
            series: [],
          },
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingTelemetry(false);
          setTelemetryProgress(null);
        }
      });

    return () => controller.abort();
  }, [caseData?.caseId, caseData?.patientId, rangeDays, customRange, refreshTick, fullResolution]);

  // Live SSE stream
  useEffect(() => {
    const activeCaseId = caseData?.caseId;
    if (!liveMode || !activeCaseId) return;

    const base = API_BASE_PATH.replace(/\/$/, '');
    const es = new EventSource(
      `${base}/cases/${encodeURIComponent(activeCaseId)}/telemetry/live`,
      { withCredentials: true },
    );

    const onTelemetry = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(String(ev.data)) as {
          earliestTimestamp?: string;
          latestTimestamp?: string;
        };
        const nowMs = Date.now();
        const latestMs = parsed.latestTimestamp
          ? new Date(parsed.latestTimestamp).getTime()
          : nowMs;
        const earliestMs = parsed.earliestTimestamp
          ? new Date(parsed.earliestTimestamp).getTime()
          : Number.NaN;
        if (Number.isNaN(latestMs)) return;

        const currentCustom = customRangeRef.current;
        const visibleStartMs = currentCustom
          ? currentCustom.start.getTime()
          : nowMs - rangeDays * 86400_000;
        const nextEndMs = currentCustom
          ? Math.max(currentCustom.end.getTime(), latestMs + 1000, nowMs)
          : Math.max(latestMs + 1000, nowMs);

        const fallbackFromMs =
          getLatestCachedTelemetryMs(activeCaseId) ?? nowMs - 15 * 60_000;
        const rawFromMs = Number.isFinite(earliestMs)
          ? Math.min(earliestMs, fallbackFromMs)
          : fallbackFromMs;
        const invalidateFromMs = Math.max(visibleStartMs, rawFromMs - 60_000);
        invalidateCaseTelemetryRange(activeCaseId, invalidateFromMs, nextEndMs + 1000);

        if (currentCustom) {
          // Custom range: keep start fixed and extend
          setCustomRange((prev) => {
            if (!prev) return prev;
            const extendedEnd = new Date(
              Math.max(prev.end.getTime(), latestMs + 1000, Date.now()),
            );
            return { start: prev.start, end: extendedEnd };
          });
        }
        
        setRefreshTick((t) => t + 1);
      } catch {
        // ignore false SSE payload
      }
    };

    es.addEventListener('telemetry', onTelemetry as EventListener);
    return () => {
      es.removeEventListener('telemetry', onTelemetry as EventListener);
      es.close();
    };
  }, [liveMode, caseData?.caseId, rangeDays]);

  const handleJumpToLatest = async () => {
    const activeCaseId = caseData?.caseId;
    if (!activeCaseId || jumpingToLatest) return;
    setJumpingToLatest(true);
    setLatestNotice(null);
    setTelemetryError(null);
    try {
      const latestIso = await fetchLatestCaseTelemetryTimestamp(activeCaseId);
      if (!latestIso) {
        setLatestNotice('No wearable data found for this case.');
        return;
      }
      const latestMs = new Date(latestIso).getTime();
      if (Number.isNaN(latestMs)) {
        setLatestNotice('No wearable data found for this case.');
        return;
      }
      const end = new Date(latestMs + 1000);
      const start = new Date(end.getTime() - rangeDays * 86400_000);
      setCustomRange({ start, end });
    } catch (err) {
      setTelemetryError(err instanceof Error ? err.message : 'Unable to locate latest wearable data.');
    } finally {
      setJumpingToLatest(false);
    }
  };

  const handleZoomRangeChange = useCallback(
    (zoomRange: [number, number] | null) => {
      const activeCaseId = caseData?.caseId;
      const patientId = caseData?.patientId;
      if (!zoomRange || !activeCaseId || !patientId) return;

      const [zStart, zEnd] = zoomRange;
      if (zEnd - zStart > 48 * 3600_000) return;

      const activeEndMs = customRange
        ? customRange.end.getTime()
        : telemetry?.generatedAt
          ? new Date(telemetry.generatedAt).getTime()
          : Date.now();
      const activeStartMs = customRange
        ? customRange.start.getTime()
        : activeEndMs - rangeDays * 86400_000;

      if (activeEndMs - activeStartMs <= 48 * 3600_000) return;

      zoomAbortRef.current?.abort();
      const controller = new AbortController();
      zoomAbortRef.current = controller;

      void fetchHighResZoomSlice(
        activeCaseId,
        patientId,
        rangeDays,
        zStart,
        zEnd,
        activeStartMs,
        activeEndMs,
        controller.signal,
      )
        .then((enriched) => {
          if (enriched && !controller.signal.aborted) {
            setTelemetry(enriched);
          }
        })
        .catch(() => {
          // 
        });
    },
    [caseData?.caseId, caseData?.patientId, customRange, rangeDays, telemetry?.generatedAt],
  );

  useEffect(() => {
    if (!caseData?.caseId) return;
    const controller = new AbortController();
    void fetchCaseConnections(caseData.caseId, controller.signal).then((conns) => {
      if (!controller.signal.aborted) {
        setCloudConnections(conns);
      }
    });
    return () => controller.abort();
  }, [caseData?.caseId, refreshTick]);

  const hasChunkProgress = Boolean(telemetryProgress && telemetryProgress.totalChunks > 1);
  const chunkProgressRatio =
    hasChunkProgress && telemetryProgress
      ? telemetryProgress.loadedChunks / telemetryProgress.totalChunks
      : null;

  usePageLoading(loadingCase || loadingTelemetry || jumpingToLatest, chunkProgressRatio);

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

  const baseDashboardData: DashboardPayload = telemetry ?? {
    patientId: caseData.patientId,
    rangeDays,
    generatedAt: new Date().toISOString(),
    sources: [],
    series: [],
  };
  const dashboardData: DashboardPayload = {
    ...baseDashboardData,
    sources: mergeCloudConnectionsIntoSources(baseDashboardData.sources, cloudConnections),
  };

  return (
    <div className="space-y-3">
      <WearableLoadingStatus
        active={loadingTelemetry}
        loadedChunks={telemetryProgress?.loadedChunks}
        totalChunks={telemetryProgress?.totalChunks}
      />
      {telemetryError ? (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {telemetryError}
        </div>
      ) : null}
      <PatientDashboard
        data={dashboardData}
        patientMeta={patientMeta}
        storageScope={caseId}
        rangeDays={rangeDays}
        onRangeDaysChange={setRangeDays}
        customRange={customRange}
        onCustomRangeChange={setCustomRange}
        onJumpToLatest={() => void handleJumpToLatest()}
        jumpingToLatest={jumpingToLatest}
        liveMode={liveMode}
        onLiveModeChange={setLiveMode}
        onZoomRangeChange={handleZoomRangeChange}
        fullResolution={fullResolution}
        onFullResolutionChange={setFullResolution}
        onRefresh={() => {
          clearCaseTelemetryCache(caseData.caseId);
          setRefreshTick((t) => t + 1);
        }}
        onSaveNotes={setNotes}
        grafanaUrl={grafanaUrl}
      />
      <AnalysisButtons
        caseToken={caseToken}
        patientLabel={`${patientMeta.firstName} ${patientMeta.lastName}, ${patientMeta.birthDate}`}
      />
    </div>
  );
}
