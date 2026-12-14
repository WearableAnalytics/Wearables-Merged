import { getMetricConfig, getSourceColor } from './metricRegistry.ts';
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
  HEART_RATE_VARIABILITY: 'HRV_SDNN',
  HEART_RATE_VARIABILITY_RMSSD: 'HRV_RMSSD',
  HEART_RATE_VARIABILITY_SDNN: 'HRV_SDNN',
  HRV: 'HRV',
  BLOOD_OXYGEN: 'SPO2',
  OXYGEN_SATURATION: 'SPO2',
  SPO2: 'SPO2',
  BLOOD_PRESSURE: 'BLOOD_PRESSURE',
  RESPIRATORY_RATE: 'RESPIRATION',
  RESPIRATION_RATE: 'RESPIRATION',
  RESPIRATION: 'RESPIRATION',
  SLEEP_ASLEEP_DEEP: 'SLEEP_DEEP',
  SLEEP_ASLEEP_REM: 'SLEEP_REM',
  SLEEP_LIGHT: 'SLEEP_ASLEEP_CORE',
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
  TOTAL_CALORIES: 'TOTAL_CALORIES',
  BODY_WEIGHT: 'BODY_WEIGHT',
  WEIGHT: 'BODY_WEIGHT',
  BODY_MASS: 'BODY_WEIGHT',
  SKIN_TEMPERATURE: 'SKIN_TEMPERATURE',
  BODY_TEMPERATURE: 'BODY_TEMPERATURE',
};

function normalizeMetricKey(raw: string): string {
  const upper = raw
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
  return Object.hasOwn(METRIC_ALIASES, upper) ? METRIC_ALIASES[upper] : upper;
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
  if (lower.includes('google_health') || lower.includes('google-health')) return 'Google Health';
  if (lower.includes('health_connect') || lower.includes('healthconnect')) return 'Health Connect';
  return sourceId
    .split(/[_-]+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

function canonicalSourceId(raw: string): string {
  const normalized = raw.toLowerCase().replace(/[^a-z0-9]+/g, '_');
  if (normalized.includes('garmin')) return 'garmin';
  if (normalized.includes('oura')) return 'oura';
  if (normalized.includes('withings')) return 'withings';
  if (normalized.includes('polar')) return 'polar';
  if (normalized.includes('fitbit')) return 'fitbit';
  if (normalized.includes('whoop')) return 'whoop';
  if (normalized.includes('apple') || normalized.includes('healthkit')) return 'apple_health';
  if (normalized.includes('google_health')) return 'google_health';
  if (normalized.includes('health_connect') || normalized.includes('healthconnect')) return 'health_connect';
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
  const writer = asNonEmptyString(fields?.source_id);
  const polarBluetooth = fieldPlatform === 'bluetooth-le' && (writer === 'polar-ble' || writer === 'polar-band-history');
  const fieldDeviceId = asNonEmptyString(fields?.source_device_id);
  const tagDeviceId = asNonEmptyString(tags?.['source-device-id']);

  const cloudConnectorMatch = [tagDeviceId, fieldDeviceId].find((v) =>
    v?.toLowerCase().startsWith('cloud-connector:'),
  );

  // platform/provider identifier
  const platformCandidates = [
    polarBluetooth ? 'polar' : undefined,
    fieldPlatform,
    cloudConnectorMatch ? cloudConnectorMatch.slice('cloud-connector:'.length).trim() : undefined,
    asNonEmptyString(tags?.provider),
    asNonEmptyString(tags?.source),
    asNonEmptyString(tags?.['source-app']),
    fieldSourceName,
    asNonEmptyString(tags?.['source-name']),
    asNonEmptyString(tags?.['source-label']),
    tagDeviceId,
  ].filter((v): v is string => Boolean(v));

  const readablePlatform = platformCandidates.find((c) => !looksLikeOpaqueId(c));
  const rawId = readablePlatform || 'wearable';
  const id = canonicalSourceId(rawId);

  // Pick most informative device/model hint
  const hintCandidates = [
    polarBluetooth ? (writer === 'polar-ble' ? 'Bluetooth · live' : 'Bluetooth · band history') : undefined,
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
 * Finds the latest available timestamp for a case on wearables-bff
 */
export async function fetchLatestCaseTelemetryTimestamp(
  apiBase: string,
  caseId: string,
  patientId: string,
  signal?: AbortSignal,
): Promise<string | null> {
  const base = apiBase.replace(/\/$/, '');
  const response = await fetch(
    `${base}/cases/${encodeURIComponent(caseId)}/telemetry/latest`,
    {
      credentials: 'include',
      headers: { Accept: 'application/json' },
      signal,
    },
  );
  if (!response.ok) {
    throw new Error(`Failed to inspect latest telemetry (${response.status} ${response.statusText})`);
  }
  const payload = (await response.json()) as { caseId: string; patientId: string; latestTimestamp?: string | null };
  if (payload.caseId !== caseId || payload.patientId !== patientId) throw new Error('Unexpected latest telemetry response.');
  return typeof payload.latestTimestamp === 'string' ? payload.latestTimestamp : null;
}

/**
 * Fetches telemetry for a case via wearables-bff (/cases/:caseId/telemetry) -> db-lord
 */
export async function fetchCaseTelemetry(
  apiBase: string,
  caseId: string,
  patientId: string,
  rangeDays: number,
  signal?: AbortSignal,
  customRange?: { start: Date; end: Date } | null,
): Promise<DashboardPayload> {
  const base = apiBase.replace(/\/$/, '');
  const endDate = customRange ? customRange.end : new Date();
  const startDate = customRange
    ? customRange.start
    : new Date(endDate.getTime() - rangeDays * 86400_000);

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
  if (payload.caseId !== caseId || payload.patientId !== patientId || !Array.isArray(payload.items)) {
    throw new Error('Unexpected case telemetry response.');
  }
  return adaptTelemetry(payload.items, patientId, rangeDays, startDate, endDate);
}

function checkUnit(metric: string, unit: string | undefined) {
  const config = getMetricConfig(metric, undefined, unit);
  if (!unit || !config.unit || unit === config.unit) return true;
  return ({ steps: ['1', 'count'], flights: ['1', 'count'], bpm: ['/min'], brpm: ['/min'],
    '°C': ['Cel'], mmHg: ['mm[Hg]'] } as Record<string, string[]>)[config.unit]?.includes(unit);
}

export function adaptTelemetry(
  allItems: RawMeasurementPoint[], patientId: string, rangeDays: number,
  startDate: Date, endDate: Date,
): DashboardPayload {
  const sourcesMap = new Map<string, SourceInfo>();
  const seriesMap = new Map<string, MetricSeries>();

  const seen = new Map<string, string>();
  for (const item of allItems) {
    const ms = Date.parse(item.timestamp);
    if (!Number.isFinite(ms) || !item.measurement) throw new Error('Invalid measurement or time.');
    if (ms < startDate.getTime() || ms >= endDate.getTime()) continue;
    const metric = normalizeMetricKey(item.measurement);
    const { id: provider, deviceHint } = extractSource(item.tags, item.fields);
    const keyTag = asNonEmptyString(item.tags?.['source-key']) ?? asNonEmptyString(item.tags?.source_key);
    const unidentified = !keyTag || keyTag === 'legacy';
    // Provider names are display labels. Only the writer/device key identifies a source.
    const sourceId = unidentified ? JSON.stringify(['legacy', provider, item.fields?.source_id,
      item.fields?.source_device_id, item.tags?.['source-device-id']]) : keyTag;

    const existingSource = sourcesMap.get(sourceId);
    if (!existingSource) {
      sourcesMap.set(sourceId, {
        id: sourceId,
        label: formatSourceLabel(provider),
        color: getSourceColor(provider),
        unidentified,
        deviceHint,
        lastReadingAt: item.timestamp,
      });
    } else {
      if (new Date(item.timestamp).getTime() > new Date(existingSource.lastReadingAt).getTime()) {
        existingSource.lastReadingAt = item.timestamp;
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

    const key = JSON.stringify([metric, sourceId]);
    let series = seriesMap.get(key);
    const unit = item.tags?.valueUnit || item.tags?.unit || undefined;
    if (!series) {
      series = { metric, sourceId, unit, points: [], unidentified };
      seriesMap.set(key, series);
    }
    if (unit !== series.unit || !checkUnit(metric, unit)) series.issue = 'Mixed or unexpected units';
    else if (!unit && getMetricConfig(metric).unit) series.issue = 'Missing unit';
    if (primaryVal === null && !sleepStage) {
      series.issue = 'Missing measurement value';
      continue;
    }
    if (metric === 'BLOOD_PRESSURE' && secondaryVal === undefined) series.issue = 'Missing diastolic value';
    const recordId = asNonEmptyString(item.fields?.source_record_id);
    const periodStart = asNonEmptyString(item.fields?.period_start);
    const periodEnd = asNonEmptyString(item.fields?.period_end);
    const durationMinutes = parseNumeric(item.fields?.duration_minutes ?? item.fields?.duration) ?? undefined;
    if (recordId && !unidentified) {
      const identity = JSON.stringify([metric, sourceId, recordId]);
      const content = JSON.stringify([item.timestamp, primaryVal, secondaryVal, unit, periodStart, periodEnd, sleepStage, durationMinutes]);
      const previous = seen.get(identity);
      if (previous !== undefined) {
        if (previous !== content) series.issue = 'Conflicting source record';
        continue;
      }
      seen.set(identity, content);
    }

    const point: DataPoint = {
      ts: item.timestamp, periodStart, periodEnd,
      value: primaryVal ?? 0,
      ...(secondaryVal !== undefined ? { valueSecondary: secondaryVal } : {}),
      ...(sleepStage ? { stage: sleepStage } : {}),
      durationMinutes,
    };

    series.points.push(point);
  }

  const labels = new Map<string, SourceInfo[]>();
  for (const source of sourcesMap.values()) {
    if (!labels.has(source.label)) labels.set(source.label, []);
    labels.get(source.label)!.push(source);
  }
  for (const matches of labels.values()) {
    if (matches.length < 2) continue;
    matches.sort((a, b) => a.id.localeCompare(b.id)).forEach((source, i) => {
      source.label += ' ' + (i + 1);
      if (i > 0) source.color = getSourceColor(source.id);
    });
  }

  // Sort points per series
  for (const series of seriesMap.values()) {
    series.points.sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts) || a.ts.localeCompare(b.ts));
  }

  // Synthesize a combined SLEEP_STAGE hypnogram series per source from individual stage segments
  const STAGE_METRIC_MAP: Record<string, SleepStage> = {
    SLEEP_DEEP: 'deep',
    SLEEP_ASLEEP_CORE: 'light',
    SLEEP_REM: 'rem',
    SLEEP_AWAKE: 'awake',
  };
  const stageErrors = new Map<string, string>();
  const stageSegmentsBySource = new Map<string, DataPoint[]>();
  for (const series of seriesMap.values()) {
    const stage = STAGE_METRIC_MAP[series.metric];
    if (!stage || series.unidentified) continue;
    if (series.issue) {
      stageErrors.set(series.sourceId, series.issue);
      continue;
    }
    const list = stageSegmentsBySource.get(series.sourceId) ?? [];
    for (const pt of series.points) {
      if (pt.value < 0) stageErrors.set(series.sourceId, 'Invalid sleep duration');
      if (pt.value > 0) {
        list.push({
          ts: pt.ts,
          value: pt.value,
          stage,
          durationMinutes: pt.value,
        });
      }
    }
    stageSegmentsBySource.set(series.sourceId, list);
  }

  const SESSION_GAP_MS = 3 * 3600_000;

  for (const [sourceId, segments] of stageSegmentsBySource.entries()) {
    if (segments.length === 0) continue;
    segments.sort((a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime());

    // Cluster sleep segments into sessions when there is a >3h gap
    const sessions: DataPoint[][] = [];
    for (const pt of segments) {
      const startMs = new Date(pt.ts).getTime();
      const current = sessions[sessions.length - 1];
      if (!current) {
        sessions.push([pt]);
        continue;
      }
      const prev = current[current.length - 1];
      const prevEndMs = new Date(prev.ts).getTime() + prev.value * 60_000;
      if (startMs - prevEndMs > SESSION_GAP_MS) {
        sessions.push([pt]);
      } else {
        current.push(pt);
      }
    }

    // Never infer sleep duration by adding overlapping stages.
    const overlap = sessions.some(session => session.some((pt, i) => i > 0 &&
      Date.parse(pt.ts) < Date.parse(session[i - 1].ts) + session[i - 1].value * 60_000));
    const latestSession = sessions[sessions.length - 1];
    const existingKey = JSON.stringify(['SLEEP_STAGE', sourceId]);
    const distinctStarts = latestSession
      ? new Set(latestSession.map((pt) => new Date(pt.ts).getTime())).size
      : 0;
    if (!seriesMap.has(existingKey) && latestSession && distinctStarts >= 2) {
      seriesMap.set(existingKey, {
        metric: 'SLEEP_STAGE',
        sourceId,
        points: latestSession,
        issue: overlap ? 'Overlapping sleep stages' : stageErrors.get(sourceId),
      });
    }

    // If this source has no SLEEP_DURATION, sum asleep stages (deep + light + rem) per session in hours
    const durKey = JSON.stringify(['SLEEP_DURATION', sourceId]);
    const asleepKey = JSON.stringify(['SLEEP_ASLEEP', sourceId]);
    if (!seriesMap.has(durKey) && !seriesMap.has(asleepKey)) {
      const sessionPoints: DataPoint[] = sessions
        .map((session) => {
          const asleepMins = session
            .filter((pt) => pt.stage !== 'awake')
            .reduce((acc, pt) => acc + pt.value, 0);
          return {
            ts: session[0].ts,
            value: asleepMins / 60,
          };
        })
        .filter((pt) => pt.value > 0);
      if (sessionPoints.length > 0) {
        seriesMap.set(durKey, {
          metric: 'SLEEP_DURATION',
          sourceId,
          unit: 'h',
          points: sessionPoints,
          unidentified: sourcesMap.get(sourceId)?.unidentified,
          issue: overlap ? 'Overlapping sleep stages' : stageErrors.get(sourceId),
        });
      }
    }
  }

  // Convert SLEEP_ASLEEP (minutes) into SLEEP_DURATION (hours)
  for (const [key, series] of Array.from(seriesMap.entries())) {
    if (series.metric !== 'SLEEP_ASLEEP') continue;
    const durKey = JSON.stringify(['SLEEP_DURATION', series.sourceId]);
    if (!seriesMap.has(durKey)) {
      seriesMap.set(durKey, {
        metric: 'SLEEP_DURATION',
        sourceId: series.sourceId,
        unidentified: series.unidentified,
        issue: series.issue,
        unit: 'h',
        points: series.points.map((pt) => ({
          ...pt,
          value: pt.value / 60,
        })),
      });
    }
    seriesMap.delete(key);
  }

  return {
    patientId,
    rangeDays,
    generatedAt: endDate.toISOString(),
    window: [startDate.getTime(), endDate.getTime()],
    sources: Array.from(sourcesMap.values()),
    series: Array.from(seriesMap.values()),
  };
}
