import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { PageHeader } from '@/components/custom/PageHeader';
import { defaultApi } from '@/api/defaultApi';
import type { Case, Patient } from '@/api/openapi-client';
import { ResponseError } from '@/api/openapi-client/runtime';
import { useActiveCase } from '@/lib/activeCase';
import { useTheme } from '@/context/ThemeContext';
import { formatDateDayMonthYear } from '@/lib/date';
import { useMessageToast } from '@/lib/toast';
import { appRuntimeConfig } from '@/config/runtimeConfig';
import { AnalysisButtons } from '@/features/plugins/AnalysisButtons';
import { CaseQrCard } from './components/CaseQrCard';
import { CaseQrModal } from './components/CaseQrModal';
import { CaseDataPanel, type CaseDisplayItem } from './components/CaseDataPanel';
import {
  CaseMonitoringPanel,
  type MonitoringViewOption,
  type QuickRangeOption,
} from './components/CaseMonitoringPanel';

const GRAFANA_PROXY_URL = appRuntimeConfig.grafanaProxyUrl;
const GENERAL_GRAFANA_UID = 'wearables-health-real';
const MEDICAL_USE_CASE_GRAFANA_UID = 'wearables-six-min';
const AI_INSIGHTS_GRAFANA_UID = 'adgf864';
const ONE_MINUTE_MS = 60 * 1000;
const ONE_HOUR_MS = 60 * 60 * 1000;
const ONE_DAY_MS = 24 * ONE_HOUR_MS;
type RawSectionData = Record<string, unknown>;
type MonitoringViewId = 'general' | 'useCase' | 'aiInsights';

const GENERAL_QUICK_RANGE_OPTIONS: QuickRangeOption[] = [
  { label: 'Last 24h', durationMs: ONE_DAY_MS },
  { label: 'Last 48h', durationMs: 2 * ONE_DAY_MS },
  { label: 'Last 7d', durationMs: 7 * ONE_DAY_MS },
];
const SIX_MINUTE_WALKING_TEST_QUICK_RANGE_OPTIONS: QuickRangeOption[] = [
  { label: 'Last 6m', durationMs: 6 * ONE_MINUTE_MS },
  { label: 'Last 15m', durationMs: 15 * ONE_MINUTE_MS },
  { label: 'Last 30m', durationMs: 30 * ONE_MINUTE_MS },
];

const MONITORING_VIEWS: MonitoringViewOption<MonitoringViewId>[] = [
  { id: 'general', label: 'General data', kind: 'grafana' },
  { id: 'useCase', label: 'Six minute walking test', kind: 'grafana' },
  { id: 'aiInsights', label: 'AI Insights', kind: 'grafana' },
];

function toDatetimeLocalValue(date: Date): string {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 16);
}

function parseDatetimeLocalValue(value: string): Date | null {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function buildGrafanaEmbedUrl(
  baseUrl: string | undefined,
  query: string | null,
  extraParams?: Record<string, string | null | undefined>,
): string | null {
  if (!baseUrl || !query) return null;
  const params = new URLSearchParams(query);

  if (extraParams) {
    Object.entries(extraParams).forEach(([key, value]) => {
      if (value) {
        params.set(key, value);
      }
    });
  }

  return `${baseUrl}/embed?${params.toString()}`;
}

function formatFieldLabel(fieldKey: string): string {
  return fieldKey
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ')
    .replace(/\b(id|url|api|jwt)\b/gi, (match) => match.toUpperCase())
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^\w/, (char) => char.toUpperCase());
}

function formatFieldValue(value: unknown, fieldKey: string): string {
  if (value === null || value === undefined) return '—';

  if (value instanceof Date) {
    return formatDateDayMonthYear(value);
  }

  if (typeof value === 'string') {
    if (value.trim().length === 0) return '—';

    if (fieldKey.toLowerCase().includes('date')) {
      const parsedDate = new Date(value);
      if (!Number.isNaN(parsedDate.getTime())) {
        return formatDateDayMonthYear(parsedDate);
      }
    }

    return value;
  }

  if (typeof value === 'number' || typeof value === 'bigint') {
    return String(value);
  }

  if (typeof value === 'boolean') {
    return value ? 'Yes' : 'No';
  }

  if (Array.isArray(value)) {
    return value.length > 0 ? value.map((item) => formatFieldValue(item, fieldKey)).join(', ') : '—';
  }

  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function toDisplayItems(sectionData: RawSectionData | null): CaseDisplayItem[] {
  if (!sectionData) return [];

  return Object.entries(sectionData)
    .filter(([, value]) => value !== undefined)
    .map(([key, value]) => ({
      key,
      label: formatFieldLabel(key),
      value: formatFieldValue(value, key),
    }));
}

export function CasePage() {
  const { caseId } = useParams();
  const [caseData, setCaseData] = useState<Case | null>(null);
  const [patient, setPatient] = useState<Patient | null>(null);
  const [caseDetails, setCaseDetails] = useState<RawSectionData | null>(null);
  const [patientDetails, setPatientDetails] = useState<RawSectionData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const { setActiveCase, clearActiveCase, activeCase } = useActiveCase();
  const [isQrOpen, setIsQrOpen] = useState(false);
  const [isDataPanelCollapsedMobile, setIsDataPanelCollapsedMobile] = useState(false);
  const [isPatientSectionCollapsed, setIsPatientSectionCollapsed] = useState(false);
  const [isCaseSectionCollapsed, setIsCaseSectionCollapsed] = useState(false);
  const [activeMonitoringView, setActiveMonitoringView] = useState<MonitoringViewId>('general');
  const { isDark } = useTheme();
  const activeCaseRef = useRef(activeCase);
  useMessageToast('error', 'case-error', error);
  const [live, setLive] = useState(() => new URLSearchParams(window.location.search).get('live') === '1');
  const [initialWindow] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    const from = params.get('from') ?? '';
    const to = params.get('to') ?? '';
    if (/^\d{1,13}$/.test(from) && /^\d{1,13}$/.test(to) && Number(from) < Number(to)) {
      // The case date controls have minute precision. Include both edges of a shorter recording.
      return { from: Number(from), to: Math.ceil(Number(to) / ONE_MINUTE_MS) * ONE_MINUTE_MS };
    }
    const now = Date.now();
    return { from: now - ONE_DAY_MS, to: now };
  });
  const [toInput, setToInput] = useState(() => toDatetimeLocalValue(new Date(initialWindow.to)));
  const [fromInput, setFromInput] = useState(() => toDatetimeLocalValue(new Date(initialWindow.from)));

  useEffect(() => {
    activeCaseRef.current = activeCase;
  }, [activeCase]);

  useEffect(() => {
    let cancelled = false;

    const fetchCase = async () => {
      if (!caseId) {
        setError('No case ID provided.');
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);
      setCaseData(null);
      setPatient(null);
      setCaseDetails(null);
      setPatientDetails(null);

      try {
        const caseResponseRaw = await defaultApi.casesCaseIdGetRaw({ caseId });
        const caseResponseJson = (await caseResponseRaw.raw.clone().json()) as RawSectionData;
        const caseResponse = await caseResponseRaw.value();
        const patientResponseRaw = await defaultApi.patientsPatientIdGetRaw({ patientId: caseResponse.patientId });
        const patientResponseJson = (await patientResponseRaw.raw.clone().json()) as RawSectionData;
        const patientResponse = await patientResponseRaw.value();
        const currentActiveCase = activeCaseRef.current;
        const caseToken = caseResponse.caseToken ?? currentActiveCase?.caseToken ?? null;
        const mergedCase = { ...caseResponse, caseToken };

        if (cancelled) return;

        setCaseData(mergedCase);
        setPatient(patientResponse);
        setCaseDetails(caseResponseJson);
        setPatientDetails(patientResponseJson);

        const shouldUpdateActiveCase =
          !currentActiveCase ||
          currentActiveCase.caseId !== mergedCase.caseId ||
          currentActiveCase.caseToken !== mergedCase.caseToken ||
          currentActiveCase.patientId !== patientResponse.patientId;

        if (shouldUpdateActiveCase) {
          setActiveCase({ caseData: mergedCase, patient: patientResponse });
        }
      } catch (err) {
        if (cancelled) return;

        if (err instanceof ResponseError && err.response.status === 404) {
          setError('Case not found.');
        } else {
          setError(err instanceof Error ? err.message : 'Unable to load case.');
        }

        clearActiveCase();
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    fetchCase();

    return () => {
      cancelled = true;
    };
  }, [caseId, setActiveCase, clearActiveCase]);

  const patientName = useMemo(() => {
    if (!patient) return 'Case details';
    const fullName = [patient.firstName, patient.lastName].filter(Boolean).join(' ').trim();
    return fullName || 'Case details';
  }, [patient]);

  const patientDisplayItems = useMemo(() => toDisplayItems(patientDetails), [patientDetails]);
  const caseDisplayItems = useMemo(() => toDisplayItems(caseDetails), [caseDetails]);

  const timeRangeError = useMemo(() => {
    const from = parseDatetimeLocalValue(fromInput);
    const to = parseDatetimeLocalValue(toInput);
    if (!from || !to) return 'Please select a valid date and time range.';
    if (from.getTime() >= to.getTime()) return '"From" must be earlier than "To".';
    return null;
  }, [fromInput, toInput]);

  const setRangeFromNow = (durationMs: number) => {
    setLive(false);
    const now = new Date();
    const from = new Date(now.getTime() - durationMs);
    setToInput(toDatetimeLocalValue(now));
    setFromInput(toDatetimeLocalValue(from));
  };

  const grafanaBaseQuery = useMemo(() => {
    const caseToken = caseData?.caseToken?.trim();
    if (!caseToken) return null;

    const params = new URLSearchParams({
      deviceId: caseToken,
    });

    const from = parseDatetimeLocalValue(fromInput);
    const to = parseDatetimeLocalValue(toInput);
    if (live && activeMonitoringView === 'general') {
      params.set('from', 'now-30m');
      params.set('to', 'now');
    } else if (from && to && from.getTime() < to.getTime()) {
      params.set('from', String(from.getTime()));
      params.set('to', String(to.getTime()));
    }
    if (isDark) {
      params.set('theme', 'dark');
    }

    return params.toString();
  }, [caseData?.caseToken, fromInput, isDark, toInput, live, activeMonitoringView]);

  const generalGrafanaUrl = useMemo(
    () =>
      buildGrafanaEmbedUrl(GRAFANA_PROXY_URL, grafanaBaseQuery, {
        dashboardUid: GENERAL_GRAFANA_UID,
      }),
    [grafanaBaseQuery],
  );
  const useCaseGrafanaUrl = useMemo(
    () =>
      buildGrafanaEmbedUrl(GRAFANA_PROXY_URL, grafanaBaseQuery, {
        dashboardUid: MEDICAL_USE_CASE_GRAFANA_UID,
      }),
    [grafanaBaseQuery],
  );
  const aiInsightsGrafanaUrl = useMemo(
    () =>
      buildGrafanaEmbedUrl(GRAFANA_PROXY_URL, grafanaBaseQuery, {
        dashboardUid: AI_INSIGHTS_GRAFANA_UID,
      }),
    [grafanaBaseQuery],
  );
  const activeMonitoringConfig = useMemo(
    () => MONITORING_VIEWS.find((view) => view.id === activeMonitoringView) ?? MONITORING_VIEWS[0],
    [activeMonitoringView],
  );
  const activeGrafanaUrl = useMemo(() => {
    if (activeMonitoringConfig.kind !== 'grafana') return null;
    if (activeMonitoringView === 'useCase') return useCaseGrafanaUrl;
    if (activeMonitoringView === 'aiInsights') return aiInsightsGrafanaUrl;
    return generalGrafanaUrl;
  }, [
    activeMonitoringConfig.kind,
    activeMonitoringView,
    aiInsightsGrafanaUrl,
    generalGrafanaUrl,
    useCaseGrafanaUrl,
  ]);
  const activeQuickRangeOptions = useMemo(
    () =>
      activeMonitoringView === 'useCase'
        ? SIX_MINUTE_WALKING_TEST_QUICK_RANGE_OPTIONS
        : GENERAL_QUICK_RANGE_OPTIONS,
    [activeMonitoringView],
  );
  const maxToInput = toDatetimeLocalValue(new Date());

  return (
    <>
      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between md:gap-6">
        <div className="flex-1">
          <PageHeader
            label="Case"
            title={patientName}
            description={caseData ? `Internal case ${caseData.caseId}` : 'Loading case…'}
          />
        </div>
        <div className="w-full md:w-auto md:max-w-[380px] md:self-center">
          <CaseQrCard caseToken={caseData?.caseToken} onOpen={() => setIsQrOpen(true)} />
        </div>
      </div>

      <section className="grid grid-cols-1 gap-4 md:grid-cols-4 md:items-start">
        <CaseDataPanel
          loading={loading}
          error={error}
          isDataPanelCollapsedMobile={isDataPanelCollapsedMobile}
          onToggleDataPanelMobile={() => setIsDataPanelCollapsedMobile((prev) => !prev)}
          isPatientSectionCollapsed={isPatientSectionCollapsed}
          onTogglePatientSection={() => setIsPatientSectionCollapsed((prev) => !prev)}
          isCaseSectionCollapsed={isCaseSectionCollapsed}
          onToggleCaseSection={() => setIsCaseSectionCollapsed((prev) => !prev)}
          patientDisplayItems={patientDisplayItems}
          caseDisplayItems={caseDisplayItems}
        />

        <CaseMonitoringPanel
          loading={loading}
          error={error}
          monitoringViews={MONITORING_VIEWS}
          separatedMonitoringViewIds={['aiInsights']}
          activeMonitoringView={activeMonitoringView}
          onMonitoringViewChange={setActiveMonitoringView}
          activeMonitoringConfig={activeMonitoringConfig}
          live={live && activeMonitoringView === 'general'}
          onToggleLive={activeMonitoringView === 'general' ? () => setLive(!live) : undefined}
          activeQuickRangeOptions={activeQuickRangeOptions}
          onQuickRangeSelect={setRangeFromNow}
          fromInput={fromInput}
          toInput={toInput}
          maxToInput={maxToInput}
          onFromInputChange={setFromInput}
          onToInputChange={setToInput}
          timeRangeError={timeRangeError}
          activeGrafanaUrl={activeGrafanaUrl}
        />
      </section>

      <AnalysisButtons
        caseToken={caseData?.caseToken}
        patientLabel={patient?.birthDate ? `${patientName}, ${formatDateDayMonthYear(patient.birthDate)}` : patientName}
      />

      <CaseQrModal isOpen={isQrOpen} caseToken={caseData?.caseToken} onClose={() => setIsQrOpen(false)} />
    </>
  );
}
