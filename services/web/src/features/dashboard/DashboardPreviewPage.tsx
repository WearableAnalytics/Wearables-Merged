import { useEffect, useMemo, useRef, useState } from 'react';
import { FlaskConical } from 'lucide-react';
import { appRuntimeConfig } from '@/config/runtimeConfig';
import { usePageLoading } from '@/lib/pageLoading';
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
  generateSimulatedDashboard,
  SIMULATOR_SCENARIOS,
  type SimulatorScenarioId,
} from './mockSimulator';

const SCENARIO_PATIENT_META: Record<SimulatorScenarioId, PatientSidebarMeta> = {
  multi: {
    patientId: '01a1c042-683f-7566-a6ec-8a1a4b303cf6',
    firstName: 'Max',
    lastName: 'M.',
    birthDate: '01 Jan 2000',
    caseId: '01a1c042-690c-726f-b032-59470fa6f75c',
    caseToken: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJwYXRpZW50SWQiOiIwMWExYzA0Mi02ODNmLTc1NjYtYTZlYy04YTFhNGIzMDNjZjYifQ.demo',
    status: 'active',
    enrolledSince: '12 Nov 2026',
    notes: 'Wears Garmin watch during day, Oura ring overnight, Withings scale weekly.',
  },
  garmin_only: {
    patientId: '01a1c042-119b-7012-9b14-2c8e1f009a11',
    firstName: 'Anna',
    lastName: 'K.',
    birthDate: '14 May 1994',
    caseId: '01a1c042-119c-7a21-88c1-4091b2201d0e',
    caseToken: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJwYXRpZW50SWQiOiIwMWExYzA0Mi0xMTliLTcwMTItOWIxNC0yYzhlMWYwMDlhMTEifQ.demo',
    status: 'active',
    enrolledSince: '04 Nov 2026',
    notes: 'Single Garmin Venu 3 synced via Cloud Connector.',
  },
  polar_apple: {
    patientId: '01a1c042-510d-7411-b09a-9f12a44c8e20',
    firstName: 'Lukas',
    lastName: 'S.',
    birthDate: '22 Sep 1988',
    caseId: '01a1c042-510e-7b90-a71d-3381c9920f44',
    caseToken: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJwYXRpZW50SWQiOiIwMWExYzA0Mi01MTBkLTc0MTEtYjA5YS05ZjEyYTQ0YzhlMjAifQ.demo',
    status: 'active',
    enrolledSince: '18 Nov 2026',
    notes: 'Polar 360 band paired via Bluetooth + Apple Health steps.',
  },
  withings_home: {
    patientId: '01a1c042-630a-7991-c31e-5b77d2109c88',
    firstName: 'Maria',
    lastName: 'H.',
    birthDate: '09 Mar 1976',
    caseId: '01a1c042-630b-7c22-d02a-6120e44a3b19',
    caseToken: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJwYXRpZW50SWQiOiIwMWExYzA0Mi02MzBhLTc5OTEtYzMxZS01Yjc3ZDIxMDljODgifQ.demo',
    status: 'active',
    enrolledSince: '21 Nov 2026',
    notes: 'Home blood pressure & weight monitoring via Withings Cloud.',
  },
};

/**
 * Local of the data-driven dashboard
 */
export function DashboardPreviewPage() {
  const [scenarioId, setScenarioId] = useState<SimulatorScenarioId>('multi');
  const [rangeDays, setRangeDays] = useState<number>(() =>
    loadSessionValue<number>('wearables.dashboard.rangeDays', 7),
  );
  const [customRange, setCustomRange] = useState<{ start: Date; end: Date } | null>(() =>
    loadCaseCustomRange(`preview-${scenarioId}`),
  );

  useEffect(() => {
    saveSessionValue('wearables.dashboard.rangeDays', rangeDays);
  }, [rangeDays]);

  useEffect(() => {
    saveCaseCustomRange(`preview-${scenarioId}`, customRange);
  }, [scenarioId, customRange]);

  useEffect(() => {
    setCustomRange(loadCaseCustomRange(`preview-${scenarioId}`));
  }, [scenarioId]);
  const [refreshTick, setRefreshTick] = useState<number>(0);
  const [liveMode, setLiveMode] = useState<boolean>(false);
  const [fullResolution, setFullResolution] = useState<boolean>(() =>
    loadSessionValue<boolean>('wearables.dashboard.fullResolution', false),
  );
  const [notesByScenario, setNotesByScenario] = useState<Partial<Record<SimulatorScenarioId, string>>>({});
  const [simLoading, setSimLoading] = useState<{ loaded: number; total: number } | null>(null);
  const simLoadingTimerRef = useRef<number | null>(null);

  usePageLoading(
    simLoading !== null,
    simLoading ? simLoading.loaded / simLoading.total : null,
  );

  useEffect(() => {
    return () => {
      if (simLoadingTimerRef.current !== null) {
        window.clearInterval(simLoadingTimerRef.current);
      }
    };
  }, []);

  const triggerSimulatedLoading = () => {
    if (simLoadingTimerRef.current !== null) {
      window.clearInterval(simLoadingTimerRef.current);
    }
    const total = 5;
    let step = 1;
    setSimLoading({ loaded: step, total });
    simLoadingTimerRef.current = window.setInterval(() => {
      step += 1;
      if (step > total) {
        if (simLoadingTimerRef.current !== null) {
          window.clearInterval(simLoadingTimerRef.current);
          simLoadingTimerRef.current = null;
        }
        setSimLoading(null);
      } else {
        setSimLoading({ loaded: step, total });
      }
    }, 550);
  };

  useEffect(() => {
    saveSessionValue('wearables.dashboard.fullResolution', fullResolution);
  }, [fullResolution]);

  useEffect(() => {
    if (!liveMode) return;
    const id = window.setInterval(() => {
      setRefreshTick((t) => t + 1);
      setCustomRange((prev) => {
        if (!prev) return null;
        const widthMs = Math.max(60_000, prev.end.getTime() - prev.start.getTime());
        const nextEnd = new Date();
        return { start: new Date(nextEnd.getTime() - widthMs), end: nextEnd };
      });
    }, 5_000);
    return () => window.clearInterval(id);
  }, [liveMode]);

  const effectiveSimDays = useMemo(() => {
    let needed = Math.max(1, Math.ceil(rangeDays));
    if (customRange) {
      const daysBack = Math.ceil((Date.now() - customRange.start.getTime()) / 86400_000);
      if (Number.isFinite(daysBack) && daysBack > needed) {
        needed = Math.min(90, daysBack);
      }
    }
    return needed;
  }, [rangeDays, customRange]);

  const data = useMemo(
    () => generateSimulatedDashboard(scenarioId, effectiveSimDays),
    [scenarioId, effectiveSimDays, refreshTick],
  );

  const activeScenario = SIMULATOR_SCENARIOS.find((s) => s.id === scenarioId);

  const devSimulatorControl = (
    <div className="rounded-xl border border-dashed border-border p-3 space-y-2">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
        <FlaskConical className="h-3.5 w-3.5 text-primary" />
        Dev Simulator
      </div>
      <select
        aria-label="Simulator scenario"
        value={scenarioId}
        onChange={(e) => setScenarioId(e.target.value as SimulatorScenarioId)}
        className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground"
      >
        {SIMULATOR_SCENARIOS.map((sc) => (
          <option key={sc.id} value={sc.id}>
            {sc.label}
          </option>
        ))}
      </select>
      {activeScenario ? (
        <p className="text-[11px] leading-snug text-muted-foreground">
          {activeScenario.description}
        </p>
      ) : null}
      <button
        type="button"
        onClick={triggerSimulatedLoading}
        disabled={simLoading !== null}
        className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition hover:bg-muted/60 disabled:opacity-50"
      >
        {simLoading ? `Simulating (${simLoading.loaded}/${simLoading.total})...` : 'Test loading bar'}
      </button>
    </div>
  );

  const baseMeta = SCENARIO_PATIENT_META[scenarioId];
  const activeMeta: PatientSidebarMeta = {
    ...baseMeta,
    notes: notesByScenario[scenarioId] ?? baseMeta.notes,
  };
  const grafanaUrl = `${appRuntimeConfig.grafanaProxyUrl}/embed?deviceId=${encodeURIComponent(activeMeta.caseToken)}&dashboardUid=wearables-health-real`;

  const handleJumpToLatest = () => {
    let latestMs = -Infinity;
    for (const s of data.series) {
      for (const pt of s.points) {
        const ms = new Date(pt.ts).getTime();
        if (ms > latestMs) latestMs = ms;
      }
    }
    const end = Number.isFinite(latestMs) ? new Date(latestMs + 1000) : new Date();
    const start = new Date(end.getTime() - rangeDays * 86400_000);
    setCustomRange({ start, end });
  };

  return (
    <>
      <WearableLoadingStatus
        active={simLoading !== null}
        loadedChunks={simLoading?.loaded}
        totalChunks={simLoading?.total}
      />
      <PatientDashboard
        data={data}
        patientMeta={activeMeta}
        storageScope={`preview-${scenarioId}`}
        rangeDays={rangeDays}
        onRangeDaysChange={setRangeDays}
        customRange={customRange}
        onCustomRangeChange={setCustomRange}
        onJumpToLatest={handleJumpToLatest}
        liveMode={liveMode}
        onLiveModeChange={setLiveMode}
        fullResolution={fullResolution}
        onFullResolutionChange={setFullResolution}
        onRefresh={() => setRefreshTick((t) => t + 1)}
        onSaveNotes={(nextNotes) =>
          setNotesByScenario((prev) => ({ ...prev, [scenarioId]: nextNotes }))
        }
        grafanaUrl={grafanaUrl}
        sidebarFooter={devSimulatorControl}
      />
      <AnalysisButtons
        caseToken={activeMeta.caseToken}
        patientLabel={`${activeMeta.firstName} ${activeMeta.lastName}, ${activeMeta.birthDate}`}
      />
    </>
  );
}
