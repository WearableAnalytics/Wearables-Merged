import { loadSessionValue, type RangePreset } from '../dashboardSession';
import type { MetricConfig } from '../metricRegistry';
import type { MetricCategory, MetricSeries, SleepStage } from '../types';

export type MetricGroup = {
  config: MetricConfig;
  series: MetricSeries[];
};

export type ActiveTab = 'overview' | MetricCategory | 'table';

export const RANGE_OPTIONS: RangePreset[] = [
  { label: '24h', days: 1 },
  { label: '7d', days: 7 },
  { label: '14d', days: 14 },
  { label: '30d', days: 30 },
];

export const QUICK_SUGGESTION_PRESETS: RangePreset[] = [
  { label: '1h', days: 1 / 24 },
  { label: '6h', days: 0.25 },
  { label: '12h', days: 0.5 },
  { label: '3d', days: 3 },
  { label: '90d', days: 90 },
];

export type WindowStepConfig = {
  label: string;
  ms: number | null; // null = current window width
};

export const WINDOW_STEP_PRESETS: WindowStepConfig[] = [
  { label: '15m', ms: 15 * 60_000 },
  { label: '30m', ms: 30 * 60_000 },
  { label: '1h', ms: 3600_000 },
  { label: '6h', ms: 6 * 3600_000 },
  { label: '1d', ms: 86400_000 },
  { label: 'Win', ms: null },
];

export const SLEEP_STAGE_META: Record<
  SleepStage,
  { label: string; color: string; rowIndex: number }
> = {
  deep: { label: 'Deep', color: '#4F46E5', rowIndex: 0 },
  light: { label: 'Light', color: '#38BDF8', rowIndex: 1 },
  rem: { label: 'REM', color: '#A855F7', rowIndex: 2 },
  awake: { label: 'Awake', color: '#F97316', rowIndex: 3 },
};

export function formatRelativeSync(iso: string): string {
  const diffMs = Math.max(0, Date.now() - new Date(iso).getTime());
  const mins = Math.round(diffMs / 60_000);
  if (mins < 2) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return `${hrs}h ago`;
  return `${Math.round(hrs / 24)}d ago`;
}

export function formatNum(value: number, decimals = 0): string {
  return value.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

export function formatMinutes(totalMins: number): string {
  const h = Math.floor(totalMins / 60);
  const m = Math.round(totalMins % 60);
  if (h === 0) return `${m}m`;
  return `${h}h ${m}m`;
}

export function toDatetimeLocalInput(dt: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

/**
 * Inserts null breaks for line 
 */
export function insertGapsForLine(points: Array<[number, number]>): Array<[number, number | null]> {
  if (points.length <= 2) return points;
  const diffs: number[] = [];
  for (let i = 1; i < points.length; i += 1) {
    const d = points[i][0] - points[i - 1][0];
    if (d > 0) diffs.push(d);
  }
  if (diffs.length === 0) return points;
  diffs.sort((a, b) => a - b);
  // Use 75th percentile instead of median so dense intraday bursts (e.g. workouts)
  const typicalStep = diffs[Math.min(diffs.length - 1, Math.floor(diffs.length * 0.75))];
  const gapThreshold = Math.max(typicalStep * 2.5, 1000 * 60 * 60 * 2);

  const out: Array<[number, number | null]> = [points[0]];
  for (let i = 1; i < points.length; i += 1) {
    const prev = points[i - 1];
    const curr = points[i];
    if (curr[0] - prev[0] > gapThreshold) {
      out.push([prev[0] + Math.floor((curr[0] - prev[0]) / 2), null]);
    }
    out.push(curr);
  }
  return out;
}

export function combineSeriesPoints(seriesList: MetricSeries[]): Array<[number, number]> {
  const buckets = new Map<number, { sum: number; count: number }>();
  for (const s of seriesList) {
    for (const pt of s.points) {
      const ts = new Date(pt.ts).getTime();
      const key = Math.round(ts / 1_800_000) * 1_800_000;
      const entry = buckets.get(key) ?? { sum: 0, count: 0 };
      entry.sum += pt.value;
      entry.count += 1;
      buckets.set(key, entry);
    }
  }
  return Array.from(buckets.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([ts, agg]) => [ts, Number((agg.sum / agg.count).toFixed(2))]);
}

export type SleepDurationViewMode = 'stages' | 'schedule' | 'total';
export type SleepSegmentViewMode = 'nightly' | 'segments';
export type CumulativeViewMode = 'auto' | 'daily' | 'hourly';

export type WorkoutMarkerRange = {
  startMs: number;
  endMs: number;
  label: string;
  sources: string[];
  preferredSourceId?: string;
};

export function getWorkoutGlyph(label: string): string {
  const lower = label.toLowerCase();
  if (/run|jog|sprint|marathon|trail|treadmill/.test(lower)) return '🏃';
  if (/walk|hik|stroll/.test(lower)) return '🚶';
  if (/cycl|bik|spin/.test(lower)) return '🚴';
  if (/swim/.test(lower)) return '🏊';
  if (/yoga|pilates|stretch|mobility/.test(lower)) return '🧘';
  if (/strength|weight|gym|lift|crossfit|functional/.test(lower)) return '🏋';
  if (/row|kayak|paddle/.test(lower)) return '🚣';
  if (/ski|snowboard/.test(lower)) return '⛷';
  return '⚡';
}

export function isMidnightSummaryPoint(ts: string): boolean {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return false;
  const isUtcMidnight =
    d.getUTCHours() === 0 && d.getUTCMinutes() === 0 && d.getUTCSeconds() === 0;
  const isLocalMidnight =
    d.getHours() === 0 && d.getMinutes() === 0 && d.getSeconds() === 0;
  return isUtcMidnight || isLocalMidnight;
}

export function toLocalDayKey(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function formatDayKeyLabel(dayKey: string): string {
  const [y, m, d] = dayKey.split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1).toLocaleDateString('en-GB', {
    day: '2-digit',
    month: 'short',
  });
}

export function computeAgeYears(birthDate: string): number | null {
  const trimmed = birthDate.trim();
  if (!trimmed) return null;
  let dob: Date | null = null;
  const isoMatch = /^(\d{4})-(\d{1,2})-(\d{1,2})/.exec(trimmed);
  const deMatch = /^(\d{1,2})\.(\d{1,2})\.(\d{4})$/.exec(trimmed);
  if (isoMatch) {
    dob = new Date(Number(isoMatch[1]), Number(isoMatch[2]) - 1, Number(isoMatch[3]));
  } else if (deMatch) {
    dob = new Date(Number(deMatch[3]), Number(deMatch[2]) - 1, Number(deMatch[1]));
  } else {
    const parsed = new Date(trimmed);
    if (!Number.isNaN(parsed.getTime())) dob = parsed;
  }
  if (!dob || Number.isNaN(dob.getTime())) return null;

  const today = new Date();
  let age = today.getFullYear() - dob.getFullYear();
  const monthDiff = today.getMonth() - dob.getMonth();
  if (monthDiff < 0 || (monthDiff === 0 && today.getDate() < dob.getDate())) {
    age -= 1;
  }
  return age >= 0 && age <= 130 ? age : null;
}

export function loadSelectedSources(key: string): string[] {
  const raw = loadSessionValue<unknown>(key, []);
  if (Array.isArray(raw)) {
    return raw.filter((v): v is string => typeof v === 'string' && v.length > 0 && v !== 'all');
  }
  if (typeof raw === 'string' && raw.length > 0 && raw !== 'all') {
    return [raw];
  }
  return [];
}
