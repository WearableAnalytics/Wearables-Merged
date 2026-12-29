import { API_BASE_PATH } from '@/api/defaultApi';
import type {
  CloudConnectionInfo,
  DashboardPayload,
  DataPoint,
  MetricSeries,
  SleepStage,
  SourceInfo,
} from './types';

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
  HEART_RATE_VARIABILITY: 'HRV_RMSSD',
  HEART_RATE_VARIABILITY_RMSSD: 'HRV_RMSSD',
  HRV_RMSSD: 'HRV_RMSSD',
  HEART_RATE_VARIABILITY_SDNN: 'HRV_SDNN',
  HRV_SDNN: 'HRV_SDNN',
  '80404_7': 'HRV_SDNN',
  HRV: 'HRV_RMSSD',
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
  SLEEP: 'SLEEP_ASLEEP',
  SLEEP_SESSION: 'SLEEP_ASLEEP',
  STEPS: 'STEPS',
  STEP_COUNT: 'STEPS',
  FLOORS_CLIMBED: 'FLIGHTS_CLIMBED',
  CALORIES: 'CALORIES',
  ACTIVE_CALORIES: 'CALORIES',
  ACTIVE_ENERGY: 'CALORIES',
  ACTIVE_ENERGY_BURNED: 'CALORIES',
  POLAR_WORKOUT_ENERGY: 'CALORIES',
  TOTAL_CALORIES: 'CALORIES',
  POLAR_WORKOUT_DISTANCE: 'DISTANCE_WALKING_RUNNING',
  DISTANCE_DELTA: 'DISTANCE_WALKING_RUNNING',
  EXERCISE_TIME: 'WORKOUT',
  WORKOUT_ELAPSED_TIME: 'WORKOUT',
  WORKOUT_ACTIVE_TIME: 'WORKOUT',
  WORKOUT: 'WORKOUT',
  EXERCISE_SESSION: 'WORKOUT',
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

const GENERIC_FORM_FACTORS = new Set([
  'watch',
  'phone',
  'ring',
  'scale',
  'band',
  'fitness band',
  'chest strap',
  'head mounted',
  'smart scale',
]);

function isAndroidBuildId(val: string): boolean {
  // Android Build.ID values (CP4A) returned by health plugin as sourceDeviceId
  return /^[A-Z]{2,3}\d[A-Z](\.\d{6}\.\d{3}(\.[A-Z0-9]+)?)?$/.test(val.trim());
}

function isPhoneHintLine(val: string): boolean {
  const trimmed = val.trim();
  if (trimmed.includes('\n')) return false;
  return /^via\s+/i.test(trimmed) || /\((android|ios)\b/i.test(trimmed);
}

function formatReadableDeviceHint(raw: string, sourceId: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return trimmed;
  if (sourceId === 'oura') {
    const genMatch = /^(?:gen|or|ring)\s*(\d+)(?:\s+(.+))?$/i.exec(trimmed);
    if (genMatch) {
      const rest = genMatch[2]
        ? ' ' +
        genMatch[2]
          .replace(/[_-]+/g, ' ')
          .split(/\s+/)
          .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
          .join(' ')
        : '';
      return `Gen ${genMatch[1]}${rest}`;
    }
  }
  if (sourceId === 'google_health' && /\s+phone$/i.test(trimmed)) {
    return trimmed.replace(/\s+phone$/i, '').trim();
  }
  if (GENERIC_FORM_FACTORS.has(trimmed.toLowerCase())) {
    return trimmed
      .split(/\s+/)
      .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
      .join(' ');
  }
  return trimmed;
}

const GENERIC_PLATFORM_TOKENS = new Set([
  'health_connect',
  'healthconnect',
  'google_health',
  'google-health',
  'apple_health',
  'applehealth',
  'healthkit',
  'wearable',
  'legacy',
  'phone',
  'mobile',
  'unknown',
]);

function isPackageName(val: string): boolean {
  return /^[a-z0-9_]+(\.[a-z0-9_]+)+$/i.test(val.trim()) && !/^\d+(\.\d+)+$/.test(val.trim());
}

const GENERIC_PACKAGE_SEGMENTS = new Set(
  'com org net io de eu uk co app apps android google apple mobile wearable wearables health fitness client release prod dev phone watch sec'.split(' '),
);

function extractGenericPackageBrand(pkg: string): string | undefined {
  const parts = pkg
    .trim()
    .split('.')
    .map((p) => p.trim())
    .filter((p) => p && !/^[a-f0-9]{4,}$/i.test(p) && !/^[a-z]\d{2,}$/i.test(p) && !/^\d+$/.test(p));
  const meaningful = parts.filter((p) => !GENERIC_PACKAGE_SEGMENTS.has(p.toLowerCase()));
  if (meaningful.length === 0) return undefined;
  const pick = meaningful[0];
  return pick.charAt(0).toUpperCase() + pick.slice(1);
}

function formatAppOrVendorLabel(raw: string): string | undefined {
  const trimmed = raw.trim();
  const lower = trimmed.toLowerCase();
  if (!trimmed || looksLikeOpaqueId(trimmed)) return undefined;
  if (GENERIC_PLATFORM_TOKENS.has(lower.replace(/[^a-z0-9]+/g, '_'))) return undefined;
  if (lower.startsWith('cloud-connector:')) return undefined;
  // Built in OS health store
  if (lower.startsWith('com.android.healthconnect') || lower === 'com.apple.health' || lower.startsWith('com.apple.health.')) {
    return 'Phone';
  }
  // Google Health Android app kept the legacy Fitbit package ID after rebranding
  if (lower === 'com.fitbit.fitbitmobile' || lower.startsWith('com.fitbit.fitbitmobile.')) {
    return 'Google Health';
  }

  if (lower.includes('garmin')) return 'Garmin';
  if (lower.includes('polar')) return 'Polar';
  if (lower.includes('ouraring') || lower.includes('.oura')) return 'Oura';
  if (lower.includes('withings')) return 'Withings';
  if (lower.includes('fitbit')) return 'Fitbit';
  if (lower.includes('whoop')) return 'Whoop';
  if (lower.includes('shealth') || lower.includes('samsung') || lower.includes('.sec.')) return 'Samsung Health';
  if (lower.includes('apps.fitness') || lower.includes('googlefit')) return 'Google Fit';
  if (lower.includes('strava')) return 'Strava';
  if (lower.includes('huawei')) return 'Huawei Health';
  if (lower.includes('xiaomi') || lower.includes('huami') || lower.includes('zepp')) return 'Xiaomi / Zepp';
  if (lower.includes('suunto')) return 'Suunto';
  if (lower.includes('coros')) return 'Coros';
  if (lower.includes('peloton')) return 'Peloton';
  if (lower.includes('komoot')) return 'Komoot';
  if (lower.includes('myfitnesspal')) return 'MyFitnessPal';

  if (isPackageName(trimmed)) return extractGenericPackageBrand(trimmed);
  return undefined;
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

  if (id === 'health_connect' || id === 'apple_health') {
    const rawHints = [
      fieldSourceName,
      asNonEmptyString(tags?.['source-name']),
      asNonEmptyString(tags?.['device-model']),
      asNonEmptyString(tags?.device_model),
      asNonEmptyString(tags?.device),
      fieldDeviceId,
      tagDeviceId,
    ]
      .filter((v): v is string => Boolean(v && !looksLikeOpaqueId(v) && !v.toLowerCase().startsWith('cloud-connector:')))
      .flatMap((v) => v.split('|').map((seg) => seg.trim()).filter(Boolean))
      .filter((v) => !isAndroidBuildId(v));

    const phoneHint = rawHints.find((v) => isPhoneHintLine(v));

    const wearableModel = rawHints.find(
      (v) =>
        v !== phoneHint &&
        !isPackageName(v) &&
        !GENERIC_PLATFORM_TOKENS.has(v.toLowerCase().replace(/[^a-z0-9]+/g, '_')) &&
        v.toLowerCase() !== formatSourceLabel(id).toLowerCase(),
    );

    const vendorCandidates = [
      asNonEmptyString(tags?.['source-app']),
      asNonEmptyString(tags?.['source-key']),
      asNonEmptyString(tags?.source_key),
      fieldDeviceId,
      tagDeviceId,
      asNonEmptyString(tags?.source),
      asNonEmptyString(tags?.provider),
      fieldSourceName,
      asNonEmptyString(tags?.['source-name']),
    ].filter((v): v is string => Boolean(v));

    let vendorLabel: string | undefined;
    for (const candidate of vendorCandidates) {
      vendorLabel = formatAppOrVendorLabel(candidate);
      if (vendorLabel) break;
    }

    let originPart = wearableModel ? formatReadableDeviceHint(wearableModel, id) : undefined;
    if (vendorLabel) {
      // Avoid repeating the phone model on the origin line when it is already shown on the "via <Phone>" line
      const repeatsPhone =
        (vendorLabel === 'Phone' || vendorLabel === 'Google Health') &&
        Boolean(originPart) &&
        Boolean(phoneHint) &&
        phoneHint!.toLowerCase().includes(originPart!.toLowerCase());
      if (!originPart || repeatsPhone) {
        originPart = vendorLabel;
      } else if (
        vendorLabel !== 'Google Health' &&
        !originPart.toLowerCase().includes(vendorLabel.toLowerCase()) &&
        !isPackageName(vendorLabel)
      ) {
        originPart = `${vendorLabel} ${originPart}`;
      }
    }

    const parts = [originPart, phoneHint].filter((v): v is string => Boolean(v));
    const combinedHint = parts.length > 0 ? parts.join('\n') : undefined;
    return { id, deviceHint: combinedHint };
  }

  // Pick most informative device/model hint for providers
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

  const deviceHint = hintCandidates[0] ? formatReadableDeviceHint(hintCandidates[0], id) : undefined;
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
  caseId: string,
  signal?: AbortSignal,
): Promise<string | null> {
  const base = API_BASE_PATH.replace(/\/$/, '');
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
  const payload = (await response.json()) as { latestTimestamp?: string | null };
  return typeof payload.latestTimestamp === 'string' ? payload.latestTimestamp : null;
}

type CaseTelemetryCacheEntry = {
  covered: Array<[number, number]>;
  fullResCovered: Array<[number, number]>;
  itemsByKey: Map<string, { tsMs: number; item: RawMeasurementPoint }>;
};

const MAX_CACHED_CASES = 5;
const LIVE_TAIL_TOLERANCE_MS = 15_000;
const INITIAL_FAST_CHUNK_MS = 24 * 3600_000;
const BACKGROUND_CHUNK_MS = 3 * 24 * 3600_000;
const PROGRESSIVE_SPLIT_THRESHOLD_MS = 36 * 3600_000;
const HIGH_RES_THRESHOLD_MS = 48 * 3600_000;
const DOWNSAMPLE_MAX_POINTS = 1000;
const telemetryRangeCache = new Map<string, CaseTelemetryCacheEntry>();

function splitIntervalsProgressive(intervals: Array<[number, number]>): Array<[number, number]> {
  const sortedDesc = intervals.slice().sort((a, b) => b[1] - a[1]);
  const chunks: Array<[number, number]> = [];
  for (const [start, end] of sortedDesc) {
    const span = end - start;
    if (span <= PROGRESSIVE_SPLIT_THRESHOLD_MS) {
      chunks.push([start, end]);
      continue;
    }
    let cursorEnd = end;
    const firstStart = Math.max(start, cursorEnd - INITIAL_FAST_CHUNK_MS);
    chunks.push([firstStart, cursorEnd]);
    cursorEnd = firstStart;

    while (cursorEnd > start) {
      const nextStart = Math.max(start, cursorEnd - BACKGROUND_CHUNK_MS);
      chunks.push([nextStart, cursorEnd]);
      cursorEnd = nextStart;
    }
  }
  return chunks;
}

export function clearCaseTelemetryCache(caseId?: string): void {
  if (caseId) {
    telemetryRangeCache.delete(caseId);
  } else {
    telemetryRangeCache.clear();
  }
}

/**
 * Removes [fromMs, toMs] from a case's cached coverage so newly arrived (including backdated) measurements 
 */
export function invalidateCaseTelemetryRange(
  caseId: string,
  fromMs: number,
  toMs: number,
): void {
  const entry = telemetryRangeCache.get(caseId);
  if (!entry || !Number.isFinite(fromMs) || !Number.isFinite(toMs) || fromMs >= toMs) return;
  const trim = (intervals: Array<[number, number]>): Array<[number, number]> => {
    const out: Array<[number, number]> = [];
    for (const [s, e] of intervals) {
      if (e <= fromMs || s >= toMs) {
        out.push([s, e]);
      } else {
        if (s < fromMs) out.push([s, fromMs]);
        if (e > toMs) out.push([toMs, e]);
      }
    }
    return out;
  };
  entry.covered = trim(entry.covered);
  entry.fullResCovered = trim(entry.fullResCovered);
}

/** Returns the newest cached measurement timestamp (ms) for a case */
export function getLatestCachedTelemetryMs(caseId: string): number | null {
  const entry = telemetryRangeCache.get(caseId);
  if (!entry || entry.itemsByKey.size === 0) return null;
  let maxMs = -Infinity;
  for (const { tsMs } of entry.itemsByKey.values()) {
    if (tsMs > maxMs) maxMs = tsMs;
  }
  return Number.isFinite(maxMs) ? maxMs : null;
}

function mergeIntervals(intervals: Array<[number, number]>): Array<[number, number]> {
  if (intervals.length <= 1) return intervals.slice();
  const sorted = intervals
    .filter(([s, e]) => Number.isFinite(s) && Number.isFinite(e) && s < e)
    .sort((a, b) => a[0] - b[0]);
  if (sorted.length === 0) return [];
  const merged: Array<[number, number]> = [sorted[0]];
  for (let i = 1; i < sorted.length; i += 1) {
    const [s, e] = sorted[i];
    const last = merged[merged.length - 1];
    if (s <= last[1] + 1000) {
      last[1] = Math.max(last[1], e);
    } else {
      merged.push([s, e]);
    }
  }
  return merged;
}

function subtractIntervals(
  target: [number, number],
  covered: Array<[number, number]>,
): Array<[number, number]> {
  let remaining: Array<[number, number]> = [target];
  for (const [cs, ce] of covered) {
    const next: Array<[number, number]> = [];
    for (const [rs, re] of remaining) {
      if (ce <= rs || cs >= re) {
        next.push([rs, re]);
      } else {
        if (rs < cs) next.push([rs, cs]);
        if (ce < re) next.push([ce, re]);
      }
    }
    remaining = next;
    if (remaining.length === 0) break;
  }
  return remaining.filter(([s, e]) => e - s > 1000);
}

function rawItemCacheKey(item: RawMeasurementPoint): string {
  const source =
    item.tags?.source ??
    item.tags?.provider ??
    item.tags?.device ??
    (typeof item.fields?.source === 'string' ? item.fields.source : '');
  const val =
    item.value !== undefined
      ? String(item.value)
      : item.fields
        ? JSON.stringify(item.fields)
        : '';
  return `${item.timestamp}|${item.measurement}|${source}|${val}`;
}

async function fetchRawTelemetrySlice(
  base: string,
  caseId: string,
  startMs: number,
  endMs: number,
  signal?: AbortSignal,
  maxPoints?: number,
): Promise<RawMeasurementPoint[]> {
  const params = new URLSearchParams({
    start: new Date(startMs).toISOString(),
    end: new Date(endMs).toISOString(),
  });
  if (typeof maxPoints === 'number' && maxPoints > 0) {
    params.set('maxPoints', String(Math.round(maxPoints)));
  }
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
  return Array.isArray(payload.items) ? payload.items : [];
}

export type TelemetryProgressInfo = {
  loadedChunks: number;
  totalChunks: number;
};

/**
 * Fetches telemetry for a case via wearables-bff (/cases/:caseId/telemetry) -> db-lord
 * Uses an in-memory interval cache per caseId, sliding or narrowing the window only fetches uncovered edge slices
 * For larger windows (>36h), loads newest 24h first and backfills older 3 day chunks in the background via onProgress
 */
export async function fetchCaseTelemetry(
  caseId: string,
  patientId: string,
  rangeDays: number,
  signal?: AbortSignal,
  customRange?: { start: Date; end: Date } | null,
  onProgress?: (payload: DashboardPayload, progress: TelemetryProgressInfo) => void,
  forceFullRes = false,
  bypassTailTolerance = false,
): Promise<DashboardPayload> {
  const base = API_BASE_PATH.replace(/\/$/, '');
  const endDate = customRange ? customRange.end : new Date();
  const startDate = customRange
    ? customRange.start
    : new Date(endDate.getTime() - rangeDays * 86400_000);

  const reqStartMs = startDate.getTime();
  const reqEndMs = endDate.getTime();

  let entry = telemetryRangeCache.get(caseId);
  if (!entry) {
    if (telemetryRangeCache.size >= MAX_CACHED_CASES) {
      const oldestKey = telemetryRangeCache.keys().next().value;
      if (oldestKey) telemetryRangeCache.delete(oldestKey);
    }
    entry = { covered: [], fullResCovered: [], itemsByKey: new Map() };
    telemetryRangeCache.set(caseId, entry);
  }

  const requireFullRes = forceFullRes || reqEndMs - reqStartMs <= HIGH_RES_THRESHOLD_MS;
  let missing = subtractIntervals(
    [reqStartMs, reqEndMs],
    requireFullRes ? entry.fullResCovered : entry.covered,
  );
  if (!customRange && !bypassTailTolerance && missing.length > 0) {
    missing = missing.filter(([s, e]) => !(e === reqEndMs && e - s <= LIVE_TAIL_TOLERANCE_MS));
  }

  const stableEndIso = new Date(reqEndMs).toISOString();
  const sliceCachedPayload = (): DashboardPayload => {
    const items: RawMeasurementPoint[] = [];
    for (const { tsMs, item } of entry.itemsByKey.values()) {
      if (tsMs >= reqStartMs && tsMs <= reqEndMs) {
        items.push(item);
      }
    }
    return buildDashboardPayloadFromItems(patientId, rangeDays, items, stableEndIso);
  };

  if (missing.length > 0) {
    const chunks = splitIntervalsProgressive(missing);
    const totalChunks = chunks.length;

    if (onProgress && entry.itemsByKey.size > 0 && totalChunks > 1) {
      onProgress(sliceCachedPayload(), { loadedChunks: 0, totalChunks });
    }

    for (let i = 0; i < chunks.length; i += 1) {
      if (signal?.aborted) {
        throw new DOMException('Aborted', 'AbortError');
      }
      const [chunkStart, chunkEnd] = chunks[i];
      const chunkIsSmall = chunkEnd - chunkStart <= HIGH_RES_THRESHOLD_MS;
      const chunkMaxPoints = requireFullRes || chunkIsSmall ? undefined : DOWNSAMPLE_MAX_POINTS;
      const slice = await fetchRawTelemetrySlice(
        base,
        caseId,
        chunkStart,
        chunkEnd,
        signal,
        chunkMaxPoints,
      );
      for (const item of slice) {
        if (!item.timestamp || !item.measurement) continue;
        const tsMs = new Date(item.timestamp).getTime();
        if (Number.isNaN(tsMs)) continue;
        entry.itemsByKey.set(rawItemCacheKey(item), { tsMs, item });
      }
      entry.covered = mergeIntervals([...entry.covered, [chunkStart, chunkEnd]]);
      if (chunkMaxPoints === undefined) {
        entry.fullResCovered = mergeIntervals([...entry.fullResCovered, [chunkStart, chunkEnd]]);
      }

      const loadedChunks = i + 1;
      if (onProgress && loadedChunks < totalChunks && !signal?.aborted) {
        onProgress(sliceCachedPayload(), { loadedChunks, totalChunks });
      }
    }
  }

  return sliceCachedPayload();
}

/**
 * Fetches full resolution telemetry for a zoomed sub-range (<=48h) if not yet cached at full resolution
 */
export async function fetchHighResZoomSlice(
  caseId: string,
  patientId: string,
  rangeDays: number,
  zoomStartMs: number,
  zoomEndMs: number,
  activeStartMs: number,
  activeEndMs: number,
  signal?: AbortSignal,
): Promise<DashboardPayload | null> {
  const entry = telemetryRangeCache.get(caseId);
  if (!entry) return null;

  const missingFullRes = subtractIntervals([zoomStartMs, zoomEndMs], entry.fullResCovered);
  if (missingFullRes.length === 0) return null;

  const base = API_BASE_PATH.replace(/\/$/, '');
  for (const [s, e] of missingFullRes) {
    if (signal?.aborted) {
      throw new DOMException('Aborted', 'AbortError');
    }
    const slice = await fetchRawTelemetrySlice(base, caseId, s, e, signal);
    for (const item of slice) {
      if (!item.timestamp || !item.measurement) continue;
      const tsMs = new Date(item.timestamp).getTime();
      if (Number.isNaN(tsMs)) continue;
      entry.itemsByKey.set(rawItemCacheKey(item), { tsMs, item });
    }
    entry.covered = mergeIntervals([...entry.covered, [s, e]]);
    entry.fullResCovered = mergeIntervals([...entry.fullResCovered, [s, e]]);
  }

  const items: RawMeasurementPoint[] = [];
  for (const { tsMs, item } of entry.itemsByKey.values()) {
    if (tsMs >= activeStartMs && tsMs <= activeEndMs) {
      items.push(item);
    }
  }
  return buildDashboardPayloadFromItems(
    patientId,
    rangeDays,
    items,
    new Date(activeEndMs).toISOString(),
  );
}

function buildDashboardPayloadFromItems(
  patientId: string,
  rangeDays: number,
  allItems: RawMeasurementPoint[],
  generatedAtIso?: string,
): DashboardPayload {
  const sourcesMap = new Map<string, SourceInfo>();
  const seriesMap = new Map<string, MetricSeries>();

  for (const item of allItems) {
    if (!item.timestamp || !item.measurement) continue;
    const rawMeasurementKey = item.measurement
      .trim()
      .toUpperCase()
      .replace(/[^A-Z0-9]+/g, '_')
      .replace(/^_+|_+$/g, '');
    const { id: sourceId, deviceHint } = extractSource(item.tags, item.fields);
    // Apple Health EXERCISE_TIME records 1-minute Exercise ticks, not discrete workout sessions
    const metric =
      sourceId === 'apple_health' && rawMeasurementKey === 'EXERCISE_TIME'
        ? 'EXERCISE_MINUTES'
        : normalizeMetricKey(item.measurement);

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
      const splitHint = (val?: string) => {
        const lines = (val ?? '').split('\n').map((l) => l.trim()).filter(Boolean);
        const phone = lines.find((l) => isPhoneHintLine(l));
        const origins = lines
          .filter((l) => !isPhoneHintLine(l))
          .flatMap((l) => l.split(',').map((s) => s.trim()).filter(Boolean))
          .filter((o) => o !== 'Cloud Connector' && !/\b(cloud|api)\b/i.test(o));
        return { origins, phone };
      };
      const cur = splitHint(existingSource.deviceHint);
      const nxt = splitHint(deviceHint);
      const hasConcreteOrigin = (list: string[]) =>
        list.some((o) => !GENERIC_FORM_FACTORS.has(o.toLowerCase()));

      if (deviceHint) {
        const mergedOrigins = [...cur.origins];
        for (const o of nxt.origins) {
          const lowerO = o.toLowerCase();
          const existingIdx = mergedOrigins.findIndex((m) => {
            const lowerM = m.toLowerCase();
            return lowerM === lowerO || lowerM.includes(lowerO) || lowerO.includes(lowerM);
          });
          if (existingIdx === -1) {
            mergedOrigins.push(o);
          } else if (o.length > mergedOrigins[existingIdx].length) {
            mergedOrigins[existingIdx] = o;
          }
        }
        const isHealthHub = sourceId === 'health_connect' || sourceId === 'apple_health';
        // Drop generic form factors (e.g. "Watch") when concrete model is known
        const withoutGeneric =
          !isHealthHub && hasConcreteOrigin(mergedOrigins)
            ? mergedOrigins.filter((o) => !GENERIC_FORM_FACTORS.has(o.toLowerCase()))
            : mergedOrigins;
        // Drop brand name when a more specific label with the same brand prefix exists (e.g. "Garmin" + "Garmin Watch")
        const cleanedOrigins = withoutGeneric.filter((o) => {
          const prefix = `${o.toLowerCase()} `;
          return !withoutGeneric.some((other) => other.toLowerCase().startsWith(prefix));
        });
        const phone = nxt.phone ?? cur.phone;
        const parts = [cleanedOrigins.join(', '), phone].filter(Boolean);
        if (parts.length > 0) existingSource.deviceHint = parts.join('\n');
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

    const rawGranularity = item.fields?.granularity ?? item.tags?.granularity;
    if (
      metric === 'WORKOUT' &&
      typeof rawGranularity === 'string' &&
      rawGranularity.trim().toLowerCase() === 'daily'
    ) {
      continue;
    }

    const rawActivityType =
      item.fields?.workout_sport ??
      item.fields?.workout_activity_type ??
      item.fields?.sport ??
      item.fields?.activity_type ??
      item.fields?.activityType ??
      item.tags?.workout_sport ??
      item.tags?.workout_activity_type ??
      item.tags?.sport ??
      item.tags?.activityType;
    const activityType =
      typeof rawActivityType === 'string' && rawActivityType.trim().length > 0
        ? rawActivityType.trim()
        : undefined;

    const pointDeviceHint = (() => {
      if (!deviceHint) return undefined;
      const origins = deviceHint
        .split('\n')
        .map((l) => l.trim())
        .filter((l) => Boolean(l) && !isPhoneHintLine(l))
        .flatMap((l) => l.split(',').map((s) => s.trim()).filter(Boolean))
        .filter((o) => o !== 'Cloud Connector' && !/\b(cloud|api)\b/i.test(o));
      return origins.length > 0 ? origins.join(', ') : undefined;
    })();

    const point: DataPoint = {
      ts: item.timestamp,
      value: primaryVal ?? 0,
      ...(secondaryVal !== undefined ? { valueSecondary: secondaryVal } : {}),
      ...(sleepStage ? { sleepStage } : {}),
      ...(activityType ? { activityType } : {}),
      ...(pointDeviceHint ? { deviceHint: pointDeviceHint } : {}),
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

  // Sort and deduplicate exact (timestamp, value) duplicates per series (e.g. replayed webhooks)
  for (const series of seriesMap.values()) {
    series.points.sort((a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime());
    if (series.points.length > 1) {
      const deduped: DataPoint[] = [];
      for (const pt of series.points) {
        const prev = deduped[deduped.length - 1];
        if (
          prev &&
          prev.ts === pt.ts &&
          prev.value === pt.value &&
          prev.valueSecondary === pt.valueSecondary &&
          prev.stage === pt.stage &&
          prev.activityType === pt.activityType
        ) {
          continue;
        }
        deduped.push(pt);
      }
      series.points = deduped;
    }
  }

  // Synthesize a combined SLEEP_STAGE hypnogram series per source from individual stage segments
  const STAGE_METRIC_MAP: Record<string, SleepStage> = {
    SLEEP_DEEP: 'deep',
    SLEEP_LIGHT: 'light',
    SLEEP_ASLEEP_CORE: 'light',
    SLEEP_REM: 'rem',
    SLEEP_AWAKE: 'awake',
  };
  const stageSegmentsBySource = new Map<string, DataPoint[]>();
  for (const series of seriesMap.values()) {
    const stage = STAGE_METRIC_MAP[series.metric];
    if (!stage) continue;
    const list = stageSegmentsBySource.get(series.sourceId) ?? [];
    for (const pt of series.points) {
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

    const validSessions = sessions.filter(
      (s) => new Set(s.map((pt) => new Date(pt.ts).getTime())).size >= 2,
    );
    const existingKey = `SLEEP_STAGE::${sourceId}`;
    if (!seriesMap.has(existingKey) && validSessions.length > 0) {
      seriesMap.set(existingKey, {
        metric: 'SLEEP_STAGE',
        sourceId,
        points: validSessions.flat(),
      });
    }

    // If this source has no SLEEP_DURATION, sum asleep stages (deep + light + rem) per session in hours
    const durKey = `SLEEP_DURATION::${sourceId}`;
    const asleepKey = `SLEEP_ASLEEP::${sourceId}`;
    if (!seriesMap.has(durKey) && !seriesMap.has(asleepKey)) {
      const sessionPoints: DataPoint[] = sessions
        .map((session) => {
          const asleepMins = session
            .filter((pt) => pt.stage !== 'awake')
            .reduce((acc, pt) => acc + pt.value, 0);
          return {
            ts: session[0].ts,
            value: Math.round((asleepMins / 60) * 100) / 100,
          };
        })
        .filter((pt) => pt.value > 0);
      if (sessionPoints.length > 0) {
        seriesMap.set(durKey, {
          metric: 'SLEEP_DURATION',
          sourceId,
          unit: 'h',
          points: sessionPoints,
        });
      }
    }
  }

  // Convert SLEEP_ASLEEP (minutes) into SLEEP_DURATION (hours)
  for (const [key, series] of Array.from(seriesMap.entries())) {
    if (series.metric !== 'SLEEP_ASLEEP') continue;
    const durKey = `SLEEP_DURATION::${series.sourceId}`;
    if (!seriesMap.has(durKey)) {
      seriesMap.set(durKey, {
        metric: 'SLEEP_DURATION',
        sourceId: series.sourceId,
        unit: 'h',
        points: series.points.map((pt) => ({
          ...pt,
          value: Math.round((pt.value / 60) * 100) / 100,
        })),
      });
    }
    seriesMap.delete(key);
  }

  return {
    patientId,
    rangeDays,
    generatedAt: generatedAtIso ?? new Date().toISOString(),
    sources: Array.from(sourcesMap.values()),
    series: Array.from(seriesMap.values()),
  };
}

export async function fetchCaseConnections(
  caseId: string,
  signal?: AbortSignal,
): Promise<CloudConnectionInfo[]> {
  try {
    const response = await fetch(
      `${API_BASE_PATH}/cases/${encodeURIComponent(caseId)}/connections`,
      {
        credentials: 'include',
        headers: { Accept: 'application/json' },
        signal,
      },
    );
    if (!response.ok) return [];
    const data = (await response.json()) as { connections?: CloudConnectionInfo[] };
    return Array.isArray(data.connections) ? data.connections : [];
  } catch {
    return [];
  }
}

export function mergeCloudConnectionsIntoSources(
  sources: SourceInfo[],
  connections: CloudConnectionInfo[],
): SourceInfo[] {
  if (!connections.length) return sources;

  const byCanonical = new Map<string, CloudConnectionInfo>();
  for (const conn of connections) {
    byCanonical.set(canonicalSourceId(conn.provider), conn);
  }

  const matched = new Set<string>();
  const merged = sources.map((src) => {
    const canon = canonicalSourceId(src.id);
    const conn = byCanonical.get(canon);
    if (!conn) return src;
    matched.add(canon);
    return {
      ...src,
      authStatus: conn.authStatus,
      authError: conn.authError,
      authFailedAt: conn.authFailedAt,
    };
  });

  for (const [canon, conn] of byCanonical.entries()) {
    if (matched.has(canon) || conn.authStatus !== 'reauth_required') continue;
    merged.push({
      id: canon,
      label: formatSourceLabel(canon),
      lastSyncedAt: conn.lastSyncedAt ?? conn.linkedAt ?? '',
      authStatus: conn.authStatus,
      authError: conn.authError,
      authFailedAt: conn.authFailedAt,
    });
  }

  return merged;
}
