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
  const v = value.trim();
  return /^[a-f0-9]{20,}$/i.test(v) || /^[a-f0-9-]{32,}$/i.test(v);
}

function formatSourceLabel(sourceId: string): string {
  const lower = sourceId.toLowerCase();
  if (lower === 'legacy') return 'Mobile App (Legacy)';
  if (lower === 'wearable') return 'Wearables App';
  if (lower.includes('garmin')) return 'Garmin Connect';
  if (lower.includes('oura')) return 'Oura Ring';
  if (lower.includes('withings')) return 'Withings';
  if (lower.includes('polar')) return 'Polar';
  if (lower.includes('fitbit')) return 'Fitbit';
  if (lower.includes('apple') || lower.includes('healthkit')) return 'Apple Health';
  if (lower.includes('health_connect') || lower.includes('healthconnect') || lower.includes('google')) {
    return 'Health Connect';
  }
  return sourceId
    .split(/[_-]+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

function extractSource(tags: Record<string, string> | undefined): { id: string; deviceHint?: string } {
  if (!tags) return { id: 'wearable' };

  const sourceDeviceId = tags['source-device-id']?.trim() || '';
  if (sourceDeviceId.toLowerCase().startsWith('cloud-connector:')) {
    const provider = sourceDeviceId.slice('cloud-connector:'.length).trim();
    if (provider) {
      return {
        id: provider.toLowerCase().replace(/[^a-z0-9_-]+/g, '_'),
        deviceHint: 'Cloud Connector',
      };
    }
  }

  const candidates = [
    tags['source-name'],
    tags['source-label'],
    tags.provider,
    tags.source,
    tags['source-app'],
    tags['source-key'],
    tags.source_key,
    sourceDeviceId,
  ].filter((v): v is string => Boolean(v && v.trim()));

  const readable = candidates.find((c) => !looksLikeOpaqueId(c));
  const rawId = readable || 'wearable';

  const rawHint =
    tags['device-model'] ||
    tags.device_model ||
    tags.device ||
    (sourceDeviceId && sourceDeviceId !== rawId ? sourceDeviceId : undefined);
  const deviceHint = rawHint && !looksLikeOpaqueId(rawHint) ? rawHint : undefined;

  return {
    id: rawId.toLowerCase().replace(/[^a-z0-9_-]+/g, '_'),
    deviceHint,
  };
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
    const { id: sourceId, deviceHint } = extractSource(item.tags);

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
      if (!existingSource.deviceHint && deviceHint) {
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
