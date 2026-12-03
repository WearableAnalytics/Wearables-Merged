import { API_BASE_PATH } from '@/api/defaultApi';
import type { DashboardPayload, DataPoint, MetricSeries, SleepStage, SourceInfo } from './types';

type RawMeasurementPoint = {
  timestamp: string;
  measurement: string;
  value?: unknown;
  fields?: Record<string, unknown>;
  tags?: Record<string, string>;
};

type CaseTelemetryResponse = {
  caseId: string;
  patientId: string;
  items: RawMeasurementPoint[];
};

const METRIC_ALIASES: Record<string, string> = {
  HEART_RATE: 'HEART_RATE',
  HR: 'HEART_RATE',
  HEART_RATE_VARIABILITY: 'HRV',
  HEART_RATE_VARIABILITY_RMSSD: 'HRV',
  HEART_RATE_VARIABILITY_SDNN: 'HRV',
  HRV_RMSSD: 'HRV',
  HRV: 'HRV',
  BLOOD_OXYGEN: 'SPO2',
  OXYGEN_SATURATION: 'SPO2',
  SPO2: 'SPO2',
  BLOOD_PRESSURE: 'BLOOD_PRESSURE',
  RESPIRATORY_RATE: 'RESPIRATION',
  RESPIRATION_RATE: 'RESPIRATION',
  RESPIRATION: 'RESPIRATION',
  SLEEP_STAGE: 'SLEEP_STAGE',
  SLEEP_STAGES: 'SLEEP_STAGE',
  SLEEP_DURATION: 'SLEEP_DURATION',
  SLEEP_TOTAL: 'SLEEP_DURATION',
  STEPS: 'STEPS',
  STEP_COUNT: 'STEPS',
  CALORIES: 'CALORIES',
  ACTIVE_CALORIES: 'CALORIES',
  ACTIVE_ENERGY: 'CALORIES',
  ACTIVE_ENERGY_BURNED: 'CALORIES',
  TOTAL_CALORIES: 'CALORIES',
  BODY_WEIGHT: 'BODY_WEIGHT',
  WEIGHT: 'BODY_WEIGHT',
  BODY_MASS: 'BODY_WEIGHT',
  SKIN_TEMPERATURE: 'SKIN_TEMPERATURE',
  BODY_TEMPERATURE: 'SKIN_TEMPERATURE',
};

function normalizeMetricKey(raw: string): string {
  const upper = raw
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
  return METRIC_ALIASES[upper] ?? upper;
}

function looksLikeOpaqueId(value: string): boolean {
  const v = value.trim().toLowerCase();
  if (v === 'unknown' || v === 'none' || v === 'null' || v === 'n/a' || v === 'undefined') {
    return true;
  }
  return /^[a-f0-9]{20,}$/i.test(v) || /^[a-f0-9-]{32,}$/i.test(v);
}

function formatSourceLabel(sourceId: string): string {
  const lower = sourceId.toLowerCase();
  if (lower === 'legacy') return 'Mobile App';
  if (lower === 'wearable') return 'Wearables App';
  if (lower.includes('garmin')) return 'Garmin Connect';
  if (lower.includes('oura')) return 'Oura Ring';
  if (lower.includes('withings')) return 'Withings';
  if (lower.includes('polar')) return 'Polar';
  if (lower.includes('fitbit')) return 'Fitbit';
  if (lower.includes('whoop')) return 'Whoop';
  if (lower.includes('apple') || lower.includes('healthkit')) return 'Apple Health';
  if (
    lower.includes('health_connect') ||
    lower.includes('healthconnect') ||
    lower.includes('google_health') ||
    lower.includes('google-health')
  ) {
    return 'Health Connect';
  }
  return sourceId
    .split(/[_-]+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

function canonicalSourceId(raw: string): string {
  const normalized = raw.toLowerCase().replace(/[^a-z0-9_-]+/g, '_');
  if (normalized.includes('garmin')) return 'garmin';
  if (normalized.includes('oura')) return 'oura';
  if (normalized.includes('withings')) return 'withings';
  if (normalized.includes('polar')) return 'polar';
  if (normalized.includes('fitbit')) return 'fitbit';
  if (normalized.includes('whoop')) return 'whoop';
  if (normalized.includes('apple') || normalized.includes('healthkit')) return 'apple_health';
  if (
    normalized.includes('health_connect') ||
    normalized.includes('healthconnect') ||
    normalized.includes('google_health') ||
    normalized.includes('google-health')
  ) {
    return 'health_connect';
  }
  return normalized;
}

function asNonEmptyString(val: unknown): string | undefined {
  return typeof val === 'string' && val.trim() ? val.trim() : undefined;
}

function extractSource(
  tags: Record<string, string> | undefined,
  fields: Record<string, unknown> | undefined,
): { id: string; label?: string; deviceHint?: string } {
  const fieldPlatform = asNonEmptyString(fields?.source_platform);
  const fieldSourceName = asNonEmptyString(fields?.source_name);
  const fieldDeviceId = asNonEmptyString(fields?.source_device_id);
  const tagDeviceId = asNonEmptyString(tags?.['source-device-id']);

  const cloudConnectorMatch = [tagDeviceId, fieldDeviceId].find((v) =>
    v?.toLowerCase().startsWith('cloud-connector:'),
  );

  // platform/provider identifier
  const platformCandidates = [
    fieldPlatform,
    cloudConnectorMatch ? cloudConnectorMatch.slice('cloud-connector:'.length).trim() : undefined,
    asNonEmptyString(tags?.provider),
    asNonEmptyString(tags?.source),
    asNonEmptyString(tags?.['source-app']),
    fieldSourceName,
    asNonEmptyString(tags?.['source-name']),
    asNonEmptyString(tags?.['source-label']),
    asNonEmptyString(tags?.['source-key']),
    asNonEmptyString(tags?.source_key),
    tagDeviceId,
  ].filter((v): v is string => Boolean(v));

  const readablePlatform = platformCandidates.find((c) => !looksLikeOpaqueId(c));
  const rawId = readablePlatform || 'wearable';
  const id = canonicalSourceId(rawId);

  // Pick most informative device/model hint
  const hintCandidates = [
    asNonEmptyString(tags?.['device-model']),
    asNonEmptyString(tags?.device_model),
    asNonEmptyString(tags?.device),
    fieldDeviceId && !fieldDeviceId.toLowerCase().startsWith('cloud-connector:')
      ? fieldDeviceId
      : undefined,
    fieldSourceName && fieldSourceName.toLowerCase() !== formatSourceLabel(id).toLowerCase()
      ? fieldSourceName
      : undefined,
    cloudConnectorMatch ? 'Cloud Connector' : undefined,
  ].filter((v): v is string => Boolean(v && !looksLikeOpaqueId(v)));

  const deviceHint = hintCandidates[0];
  return { id, deviceHint };
}

function parseNumeric(val: unknown): number | null {
  if (typeof val === 'number' && Number.isFinite(val)) return val;
  if (typeof val === 'string' && val.trim() !== '') {
    const n = Number(val);
    if (Number.isFinite(n)) return n;
  }
  return null;
}

function parseSleepStage(val: unknown): SleepStage | undefined {
  if (typeof val === 'string') {
    const s = val.toLowerCase();
    if (s.includes('deep')) return 'deep';
    if (s.includes('rem')) return 'rem';
    if (s.includes('awake') || s.includes('wake')) return 'awake';
    if (s.includes('light') || s.includes('core') || s.includes('asleep')) return 'light';
  }
  return undefined;
}

/**
 * Fetches telemetry for a case via wearables-bff (/cases/:caseId/telemetry) -> db-lord
 */
export async function fetchCaseTelemetry(
  caseId: string,
  patientId: string,
  rangeDays: number,
  signal?: AbortSignal,
): Promise<DashboardPayload> {
  const base = API_BASE_PATH.replace(/\/$/, '');
  const endDate = new Date();
  const startDate = new Date(endDate.getTime() - rangeDays * 86400_000);

  const params = new URLSearchParams({
    start: startDate.toISOString(),
    end: endDate.toISOString(),
  });

  const response = await fetch(
    `${base}/cases/${encodeURIComponent(caseId)}/telemetry?${params.toString()}`,
    {
      credentials: 'include',
      headers: { Accept: 'application/json' },
      signal,
    },
  );

  if (!response.ok) {
    throw new Error(`Failed to load telemetry (${response.status} ${response.statusText})`);
  }

  const payload = (await response.json()) as CaseTelemetryResponse;
  const allItems: RawMeasurementPoint[] = Array.isArray(payload.items) ? payload.items : [];

  const sourcesMap = new Map<string, SourceInfo>();
  const seriesMap = new Map<string, MetricSeries>();

  for (const item of allItems) {
    if (!item.timestamp || !item.measurement) continue;
    const metric = normalizeMetricKey(item.measurement);
    const { id: sourceId, deviceHint } = extractSource(item.tags, item.fields);

    const existingSource = sourcesMap.get(sourceId);
    if (!existingSource) {
      sourcesMap.set(sourceId, {
        id: sourceId,
        label: formatSourceLabel(sourceId),
        deviceHint,
        lastSyncedAt: item.timestamp,
      });
    } else {
      if (new Date(item.timestamp).getTime() > new Date(existingSource.lastSyncedAt).getTime()) {
        existingSource.lastSyncedAt = item.timestamp;
      }
      if (
        deviceHint &&
        (!existingSource.deviceHint || existingSource.deviceHint === 'Cloud Connector') &&
        deviceHint !== 'Cloud Connector'
      ) {
        existingSource.deviceHint = deviceHint;
      }
    }

    const primaryVal =
      parseNumeric(item.value) ??
      parseNumeric(item.fields?.systolic) ??
      parseNumeric(item.fields?.value);
    const secondaryVal = parseNumeric(item.fields?.diastolic) ?? undefined;
    const sleepStage =
      metric === 'SLEEP_STAGE'
        ? parseSleepStage(item.value ?? item.fields?.stage ?? item.tags?.stage)
        : undefined;

    if (primaryVal === null && !sleepStage) continue;

    const point: DataPoint = {
      ts: item.timestamp,
      value: primaryVal ?? 0,
      ...(secondaryVal !== undefined ? { valueSecondary: secondaryVal } : {}),
      ...(sleepStage ? { sleepStage } : {}),
      ...(parseNumeric(item.fields?.duration_minutes ?? item.fields?.duration) !== null
        ? {
          durationMinutes:
            parseNumeric(item.fields?.duration_minutes ?? item.fields?.duration) ?? undefined,
        }
        : {}),
    };

    const key = `${metric}::${sourceId}`;
    let series = seriesMap.get(key);
    if (!series) {
      const unit = item.tags?.valueUnit || item.tags?.unit || undefined;
      series = {
        metric,
        sourceId,
        unit,
        points: [],
      };
      seriesMap.set(key, series);
    }
    series.points.push(point);
  }

  // Sort points per series
  for (const series of seriesMap.values()) {
    series.points.sort((a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime());
  }

  return {
    patientId,
    rangeDays,
    generatedAt: new Date().toISOString(),
    sources: Array.from(sourcesMap.values()),
    series: Array.from(seriesMap.values()),
  };
}
