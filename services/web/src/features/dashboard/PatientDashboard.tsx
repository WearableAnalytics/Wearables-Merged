import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import type { EChartsOption, SeriesOption } from 'echarts';
import QRCode from 'qrcode';
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  CalendarRange,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  Layers,
  Maximize2,
  Minus,
  Pencil,
  Plus,
  // Printer,
  QrCode,
  RefreshCw,
  RotateCcw,
  SkipForward,
  Table2,
  UserRound,
  X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useTheme } from '@/context/ThemeContext';
import { EChartBox } from './EChartBox';
import { WorkoutTimelineCard } from './WorkoutTimelineCard';
import {
  loadCustomRangePresets,
  loadSessionValue,
  saveCustomRangePresets,
  saveSessionValue,
  type RangePreset,
} from './dashboardSession';
import {
  CATEGORY_LABELS,
  CATEGORY_ORDER,
  getMetricConfig,
  getSourceColor,
  type MetricConfig,
} from './metricRegistry';
import type { DashboardPayload, MetricCategory, MetricSeries, SleepStage, SourceInfo } from './types';

export type PatientSidebarMeta = {
  patientId: string;
  firstName: string;
  lastName: string;
  birthDate: string;
  caseId: string;
  caseToken: string;
  status: 'active' | 'paused' | 'completed';
  studyArm?: string;
  enrolledSince?: string;
  notes?: string;
};

type PatientDashboardProps = {
  data: DashboardPayload;
  patientMeta?: PatientSidebarMeta;
  storageScope?: string;
  rangeDays: number;
  onRangeDaysChange?: (days: number) => void;
  customRange?: { start: Date; end: Date } | null;
  onCustomRangeChange?: (range: { start: Date; end: Date } | null) => void;
  onJumpToLatest?: () => void;
  jumpingToLatest?: boolean;
  liveMode?: boolean;
  onLiveModeChange?: (live: boolean) => void;
  onZoomRangeChange?: (range: [number, number] | null) => void;
  fullResolution?: boolean;
  onFullResolutionChange?: (full: boolean) => void;
  onRefresh?: () => void;
  onSaveNotes?: (notes: string) => void;
  grafanaUrl?: string;
  sidebarFooter?: ReactNode;
};

type MetricGroup = {
  config: MetricConfig;
  series: MetricSeries[];
};

type ActiveTab = 'overview' | MetricCategory | 'table';

const RANGE_OPTIONS: RangePreset[] = [
  { label: '24h', days: 1 },
  { label: '7d', days: 7 },
  { label: '14d', days: 14 },
  { label: '30d', days: 30 },
];

const QUICK_SUGGESTION_PRESETS: RangePreset[] = [
  { label: '1h', days: 1 / 24 },
  { label: '6h', days: 0.25 },
  { label: '12h', days: 0.5 },
  { label: '3d', days: 3 },
  { label: '90d', days: 90 },
];

type WindowStepConfig = {
  label: string;
  ms: number | null; // null = current window width
};

const WINDOW_STEP_PRESETS: WindowStepConfig[] = [
  { label: '15m', ms: 15 * 60_000 },
  { label: '30m', ms: 30 * 60_000 },
  { label: '1h', ms: 3600_000 },
  { label: '6h', ms: 6 * 3600_000 },
  { label: '1d', ms: 86400_000 },
  { label: 'Win', ms: null },
];

const SLEEP_STAGE_META: Record<
  SleepStage,
  { label: string; color: string; rowIndex: number }
> = {
  deep: { label: 'Deep', color: '#4F46E5', rowIndex: 0 },
  light: { label: 'Light', color: '#38BDF8', rowIndex: 1 },
  rem: { label: 'REM', color: '#A855F7', rowIndex: 2 },
  awake: { label: 'Awake', color: '#F97316', rowIndex: 3 },
};

function formatRelativeSync(iso: string): string {
  const diffMs = Math.max(0, Date.now() - new Date(iso).getTime());
  const mins = Math.round(diffMs / 60_000);
  if (mins < 2) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return `${hrs}h ago`;
  return `${Math.round(hrs / 24)}d ago`;
}

function formatNum(value: number, decimals = 0): string {
  return value.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function formatMinutes(totalMins: number): string {
  const h = Math.floor(totalMins / 60);
  const m = Math.round(totalMins % 60);
  if (h === 0) return `${m}m`;
  return `${h}h ${m}m`;
}

function toDatetimeLocalInput(dt: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

const HOURS_24 = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0'));
const MINUTES_60 = Array.from({ length: 60 }, (_, i) => String(i).padStart(2, '0'));

function DateTimeSplitInput({
  value,
  minDate,
  maxDate,
  disabled,
  onChange,
}: {
  value: string;
  minDate?: string;
  maxDate?: string;
  disabled?: boolean;
  onChange: (next: string) => void;
}) {
  const [timeOpen, setTimeOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const activeHourRef = useRef<HTMLButtonElement | null>(null);
  const activeMinRef = useRef<HTMLButtonElement | null>(null);
  const [datePart = '', timePart = '00:00'] = value.split('T');
  const [hourPart = '00', minutePart = '00'] = timePart.split(':');

  useEffect(() => {
    if (disabled) setTimeOpen(false);
  }, [disabled]);

  useEffect(() => {
    if (!timeOpen) return;
    activeHourRef.current?.scrollIntoView({ block: 'center' });
    activeMinRef.current?.scrollIntoView({ block: 'center' });
  }, [timeOpen]);

  useEffect(() => {
    if (!timeOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setTimeOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setTimeOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [timeOpen]);

  const update = (nextDate: string, nextTime: string) => {
    if (!nextDate || !nextTime) return;
    onChange(`${nextDate}T${nextTime}`);
  };

  return (
    <div
      ref={containerRef}
      className={`relative inline-flex items-center rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground ${disabled ? 'opacity-50' : ''
        }`}
    >
      <input
        type="date"
        value={datePart}
        min={minDate}
        max={maxDate}
        disabled={disabled}
        onChange={(e) => update(e.target.value, `${hourPart}:${minutePart}`)}
        className="bg-transparent text-xs text-foreground outline-none"
      />
      <span className="mx-1.5 h-3.5 w-px bg-border/80" aria-hidden="true" />
      <input
        type="time"
        value={`${hourPart}:${minutePart}`}
        disabled={disabled}
        onChange={(e) => update(datePart, e.target.value)}
        className="w-[46px] bg-transparent text-xs text-foreground outline-none [&::-webkit-calendar-picker-indicator]:hidden"
      />
      <button
        type="button"
        disabled={disabled}
        title="Select time"
        aria-label="Select time"
        onClick={() => setTimeOpen((v) => !v)}
        className="ml-1 inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground hover:bg-muted/70 hover:text-foreground disabled:pointer-events-none"
      >
        <Clock className="h-3.5 w-3.5" />
      </button>

      {timeOpen ? (
        <div className="absolute right-0 top-full z-40 mt-1.5 w-36 rounded-lg border border-border bg-popover p-2 text-popover-foreground shadow-lg">
          <div className="mb-1 grid grid-cols-2 gap-1 text-center text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
            <span>Hr</span>
            <span>Min</span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <div className="max-h-44 overflow-y-auto space-y-0.5 [&::-webkit-scrollbar]:w-1 [&::-webkit-scrollbar-track]:bg-transparent [&::-webkit-scrollbar-button]:hidden [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-transparent hover:[&::-webkit-scrollbar-thumb]:bg-muted-foreground/40">
              {HOURS_24.map((h) => {
                const active = h === hourPart;
                return (
                  <button
                    key={h}
                    ref={active ? activeHourRef : null}
                    type="button"
                    onClick={() => update(datePart, `${h}:${minutePart}`)}
                    className={`w-full rounded px-1.5 py-1 text-center text-xs transition-colors ${active
                      ? 'bg-primary text-primary-foreground font-semibold'
                      : 'hover:bg-muted/70 text-foreground'
                      }`}
                  >
                    {h}
                  </button>
                );
              })}
            </div>
            <div className="max-h-44 overflow-y-auto space-y-0.5 [&::-webkit-scrollbar]:w-1 [&::-webkit-scrollbar-track]:bg-transparent [&::-webkit-scrollbar-button]:hidden [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-transparent hover:[&::-webkit-scrollbar-thumb]:bg-muted-foreground/40">
              {MINUTES_60.map((m) => {
                const active = m === minutePart;
                return (
                  <button
                    key={m}
                    ref={active ? activeMinRef : null}
                    type="button"
                    onClick={() => update(datePart, `${hourPart}:${m}`)}
                    className={`w-full rounded px-1.5 py-1 text-center text-xs transition-colors ${active
                      ? 'bg-primary text-primary-foreground font-semibold'
                      : 'hover:bg-muted/70 text-foreground'
                      }`}
                  >
                    {m}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/**
 * Inserts null breaks for line 
 */
function insertGapsForLine(points: Array<[number, number]>): Array<[number, number | null]> {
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

function combineSeriesPoints(seriesList: MetricSeries[]): Array<[number, number]> {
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

type SleepBlock = {
  stage: SleepStage;
  rowIndex: number;
  startMs: number;
  endMs: number;
  durationMins: number;
};

function splitSleepSessions(series: MetricSeries): MetricSeries[] {
  const SESSION_GAP_MS = 3 * 3600_000;
  const pts = [...series.points].sort(
    (a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime(),
  );
  if (pts.length === 0) return [];
  const sessions: MetricSeries[] = [];
  let current: typeof pts = [pts[0]];
  for (let i = 1; i < pts.length; i += 1) {
    const prev = current[current.length - 1];
    const prevStart = new Date(prev.ts).getTime();
    const prevDurMs =
      typeof prev.durationMinutes === 'number' && prev.durationMinutes > 0
        ? prev.durationMinutes * 60_000
        : 0;
    const curStart = new Date(pts[i].ts).getTime();
    if (curStart - (prevStart + prevDurMs) > SESSION_GAP_MS) {
      sessions.push({ ...series, points: current });
      current = [pts[i]];
    } else {
      current.push(pts[i]);
    }
  }
  if (current.length > 0) {
    sessions.push({ ...series, points: current });
  }
  return sessions;
}

function computeSleepBlocks(series: MetricSeries): {
  blocks: SleepBlock[];
  totals: Record<SleepStage, number>;
} {
  const totals: Record<SleepStage, number> = { deep: 0, light: 0, rem: 0, awake: 0 };
  const pts = [...series.points].sort(
    (a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime(),
  );
  const blocks: SleepBlock[] = [];
  for (let i = 0; i < pts.length; i += 1) {
    const stage: SleepStage =
      pts[i].stage ??
      (pts[i].value === 1
        ? 'deep'
        : pts[i].value === 2
          ? 'light'
          : pts[i].value === 3
            ? 'rem'
            : 'awake');
    const startMs = new Date(pts[i].ts).getTime();
    const nextStartMs =
      i < pts.length - 1 ? new Date(pts[i + 1].ts).getTime() : Number.POSITIVE_INFINITY;
    const explicitDur = pts[i].durationMinutes;
    const durationMs =
      typeof explicitDur === 'number' && explicitDur > 0
        ? explicitDur * 60_000
        : Number.POSITIVE_INFINITY;
    const endMs =
      i < pts.length - 1
        ? Math.min(nextStartMs, startMs + durationMs)
        : Number.isFinite(durationMs)
          ? startMs + durationMs
          : startMs;
    if (!Number.isFinite(endMs) || endMs <= startMs) continue;
    const durationMins = (endMs - startMs) / 60_000;
    totals[stage] += durationMins;
    blocks.push({
      stage,
      rowIndex: SLEEP_STAGE_META[stage].rowIndex,
      startMs,
      endMs,
      durationMins,
    });
  }
  return { blocks, totals };
}

function pickBestSleepSeries(series: MetricSeries[]): MetricSeries {
  return (
    series
      .map((s) => ({ s, computed: computeSleepBlocks(s) }))
      .sort((a, b) => b.computed.blocks.length - a.computed.blocks.length)[0]?.s ?? series[0]
  );
}

type SleepDurationViewMode = 'stages' | 'schedule' | 'total';
type SleepSegmentViewMode = 'nightly' | 'segments';
type CumulativeViewMode = 'auto' | 'daily' | 'hourly';

type SleepNightSummary = {
  label: string;
  startMs: number;
  endMs: number;
  totals: Record<SleepStage, number>;
  asleepMins: number;
  totalBedMins: number;
  startClockHour: number;
  endClockHour: number;
};

function toNoonShiftedHour(ms: number): number {
  const d = new Date(ms);
  const h = d.getHours() + d.getMinutes() / 60;
  return h < 12 ? h + 24 : h;
}

function formatClockHourLabel(shiftedHour: number): string {
  const h = ((Math.floor(shiftedHour) % 24) + 24) % 24;
  return `${String(h).padStart(2, '0')}:00`;
}

function extractSleepNightSummaries(sleepStageSeries: MetricSeries): SleepNightSummary[] {
  const sessions = splitSleepSessions(sleepStageSeries);
  const rawNights: Array<Omit<SleepNightSummary, 'label'> & { baseDate: string }> = [];

  for (const session of sessions) {
    const { blocks, totals } = computeSleepBlocks(session);
    if (blocks.length === 0) continue;
    const startMs = blocks[0].startMs;
    const endMs = blocks[blocks.length - 1].endMs;
    const asleepMins = totals.deep + totals.light + totals.rem;
    const totalBedMins = asleepMins + totals.awake;
    if (totalBedMins <= 0) continue;

    const startClockHour = toNoonShiftedHour(startMs);
    const durationHours = (endMs - startMs) / 3600_000;
    const endClockHour = startClockHour + Math.max(0.25, durationHours);
    const baseDate = new Date(endMs).toLocaleDateString('en-GB', {
      day: '2-digit',
      month: 'short',
    });

    rawNights.push({
      baseDate,
      startMs,
      endMs,
      totals,
      asleepMins,
      totalBedMins,
      startClockHour,
      endClockHour,
    });
  }

  rawNights.sort((a, b) => a.startMs - b.startMs);
  const dateCounts = new Map<string, number>();
  for (const n of rawNights) {
    dateCounts.set(n.baseDate, (dateCounts.get(n.baseDate) ?? 0) + 1);
  }

  return rawNights.map((n) => {
    const isDup = (dateCounts.get(n.baseDate) ?? 0) > 1;
    const timeSuffix = isDup
      ? ` ${new Date(n.startMs).toLocaleTimeString('en-GB', {
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      })}`
      : '';
    return {
      label: `${n.baseDate}${timeSuffix}`,
      startMs: n.startMs,
      endMs: n.endMs,
      totals: n.totals,
      asleepMins: n.asleepMins,
      totalBedMins: n.totalBedMins,
      startClockHour: n.startClockHour,
      endClockHour: n.endClockHour,
    };
  });
}

function buildSleepStagesStackedOption(
  nights: SleepNightSummary[],
  isDark: boolean,
  referenceBand?: [number, number],
): EChartsOption {
  const axisColor = isDark ? '#94a3b8' : '#64748b';
  const splitLineColor = isDark ? 'rgba(148,163,184,0.12)' : 'rgba(15,23,42,0.08)';
  const tooltipBg = isDark ? '#0f172a' : '#ffffff';
  const tooltipBorder = isDark ? '#334155' : '#e2e8f0';
  const tooltipText = isDark ? '#f8fafc' : '#0f172a';
  const stageOrder: SleepStage[] = ['deep', 'light', 'rem', 'awake'];

  return {
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: tooltipBg,
      borderColor: tooltipBorder,
      textStyle: { color: tooltipText, fontSize: 12 },
      formatter: (params: unknown) => {
        const list = Array.isArray(params) ? params : [];
        const idx = (list[0] as { dataIndex?: number } | undefined)?.dataIndex ?? -1;
        const night = nights[idx];
        if (!night) return '';
        const fmt = (ms: number) =>
          new Date(ms).toLocaleTimeString('en-GB', {
            hour: '2-digit',
            minute: '2-digit',
            hour12: false,
          });
        const rows = stageOrder
          .map((st) => {
            const mins = night.totals[st];
            const pct =
              night.totalBedMins > 0 ? Math.round((mins / night.totalBedMins) * 100) : 0;
            const meta = SLEEP_STAGE_META[st];
            return `<div style="display:flex;justify-content:space-between;gap:14px;">
              <span><span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${meta.color};margin-right:6px;"></span>${meta.label}</span>
              <span><strong>${formatMinutes(mins)}</strong> (${pct}%)</span>
            </div>`;
          })
          .join('');
        return `<div style="min-width:170px">
          <div style="font-weight:600;margin-bottom:2px">${night.label} · ${fmt(night.startMs)}-${fmt(night.endMs)}</div>
          <div style="font-size:11px;opacity:0.75;margin-bottom:6px">Asleep: ${formatMinutes(night.asleepMins)} · In bed: ${formatMinutes(night.totalBedMins)}</div>
          ${rows}
        </div>`;
      },
    },
    legend: {
      top: 0,
      right: 0,
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { color: axisColor, fontSize: 11 },
    },
    grid: { top: 28, right: 14, bottom: 26, left: 42 },
    xAxis: {
      type: 'category',
      data: nights.map((n) => n.label),
      axisLabel: { color: axisColor, fontSize: 11 },
      axisLine: { lineStyle: { color: splitLineColor } },
    },
    yAxis: {
      type: 'value',
      name: 'h',
      nameTextStyle: { color: axisColor, fontSize: 10 },
      axisLabel: { color: axisColor, fontSize: 11 },
      splitLine: { lineStyle: { color: splitLineColor } },
    },
    series: stageOrder.map((stage, i) => ({
      name: SLEEP_STAGE_META[stage].label,
      type: 'bar',
      stack: 'sleep',
      barMaxWidth: 28,
      itemStyle: {
        color: SLEEP_STAGE_META[stage].color,
        borderRadius: stage === 'awake' ? [4, 4, 0, 0] : [0, 0, 0, 0],
      },
      data: nights.map((n) => Number((n.totals[stage] / 60).toFixed(2))),
      markArea:
        i === 0 && referenceBand
          ? {
            silent: true,
            itemStyle: {
              color: isDark ? 'rgba(34,197,94,0.06)' : 'rgba(34,197,94,0.07)',
            },
            data: [[{ yAxis: referenceBand[0] }, { yAxis: referenceBand[1] }]],
          }
          : undefined,
    })),
  };
}

function buildSleepSingleNightDonutOption(
  night: SleepNightSummary,
  isDark: boolean,
): EChartsOption {
  const tooltipBg = isDark ? '#0f172a' : '#ffffff';
  const tooltipBorder = isDark ? '#334155' : '#e2e8f0';
  const tooltipText = isDark ? '#f8fafc' : '#0f172a';
  const stageOrder: SleepStage[] = ['deep', 'light', 'rem', 'awake'];

  return {
    tooltip: {
      trigger: 'item',
      backgroundColor: tooltipBg,
      borderColor: tooltipBorder,
      textStyle: { color: tooltipText, fontSize: 12 },
      formatter: (params: unknown) => {
        const p = params as { name?: string; value?: number; percent?: number };
        const mins = typeof p.value === 'number' ? p.value : 0;
        const pct = typeof p.percent === 'number' ? Math.round(p.percent) : 0;
        return `<strong>${p.name ?? ''}</strong>: ${formatMinutes(mins)} (${pct}%)`;
      },
    },
    series: [
      {
        type: 'pie',
        radius: ['58%', '82%'],
        center: ['50%', '50%'],
        avoidLabelOverlap: false,
        itemStyle: {
          borderRadius: 4,
          borderColor: isDark ? '#0b1220' : '#ffffff',
          borderWidth: 2,
        },
        label: {
          show: true,
          position: 'center',
          formatter: () => `{val|${formatMinutes(night.asleepMins)}}\n{sub|Asleep}`,
          rich: {
            val: {
              fontSize: 15,
              fontWeight: 700,
              color: tooltipText,
              lineHeight: 20,
            },
            sub: {
              fontSize: 10,
              color: isDark ? '#94a3b8' : '#64748b',
              lineHeight: 14,
            },
          },
        },
        labelLine: { show: false },
        data: stageOrder
          .map((st) => ({
            name: SLEEP_STAGE_META[st].label,
            value: Math.round(night.totals[st]),
            itemStyle: { color: SLEEP_STAGE_META[st].color },
          }))
          .filter((d) => d.value > 0),
      },
    ],
  };
}

function renderSingleReadingView(
  group: MetricGroup,
  sourceMap: Map<string, SourceInfo>,
) {
  const { config, series } = group;
  const rows = series
    .map((s) => {
      const pt = s.points[0];
      if (!pt) return null;
      const src = sourceMap.get(s.sourceId);
      const color = getSourceColor(s.sourceId, src?.color);
      const dt = new Date(pt.ts);
      const tsLabel = dt.toLocaleDateString('en-GB', {
        day: '2-digit',
        month: 'short',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      });

      let formattedValue: string;
      if (config.chartKind === 'blood_pressure' && typeof pt.valueSecondary === 'number') {
        formattedValue = `${formatNum(pt.value, 0)} / ${formatNum(pt.valueSecondary, 0)}${config.unit ? ` ${config.unit}` : ''}`;
      } else if (config.unit === 'min' && pt.value >= 60) {
        formattedValue = formatMinutes(pt.value);
      } else {
        const dec = config.decimals ?? 1;
        formattedValue = `${formatNum(pt.value, dec)}${config.unit ? ` ${config.unit}` : ''}`;
      }

      const baselineDelta =
        typeof s.baselineMean === 'number' && Number.isFinite(s.baselineMean)
          ? pt.value - s.baselineMean
          : null;

      return {
        sourceId: s.sourceId,
        label: src?.label ?? s.sourceId,
        color,
        tsLabel,
        value: pt.value,
        formattedValue,
        baselineDelta,
      };
    })
    .filter((r): r is NonNullable<typeof r> => r !== null);

  const refBand = config.referenceBand;
  const bandMin = refBand ? Math.min(refBand[0], ...rows.map((r) => r.value)) * 0.9 : 0;
  const bandMax = refBand ? Math.max(refBand[1], ...rows.map((r) => r.value)) * 1.1 : 100;
  const span = Math.max(1e-6, bandMax - bandMin);

  return (
    <div className="flex flex-col gap-2.5 pt-1">
      {rows.map((row) => {
        const refStartPct = refBand ? ((refBand[0] - bandMin) / span) * 100 : 0;
        const refWidthPct = refBand ? ((refBand[1] - refBand[0]) / span) * 100 : 0;
        const markerPct = refBand
          ? Math.min(98, Math.max(2, ((row.value - bandMin) / span) * 100))
          : 0;
        const inRef = refBand ? row.value >= refBand[0] && row.value <= refBand[1] : true;

        return (
          <div
            key={row.sourceId}
            className="rounded-lg border border-border/70 bg-muted/20 px-3.5 py-2.5 space-y-2"
          >
            <div className="flex items-baseline justify-between gap-3">
              <div className="flex items-center gap-2 min-w-0">
                <span
                  className="h-2.5 w-2.5 shrink-0 rounded-full"
                  style={{ backgroundColor: row.color }}
                />
                <span className="truncate text-xs font-medium text-foreground">{row.label}</span>
                <span className="text-[11px] text-muted-foreground">· {row.tsLabel}</span>
              </div>
              <div className="text-right">
                <span className="text-lg font-bold tracking-tight text-foreground">
                  {row.formattedValue}
                </span>
              </div>
            </div>

            {refBand ? (
              <div className="space-y-1">
                <div
                  className="relative h-2 w-full rounded-full bg-muted/50 overflow-hidden"
                  title={`Green band = target reference (${refBand[0]}-${refBand[1]} ${config.unit})`}
                >
                  <div
                    className="absolute top-0 bottom-0 rounded-full bg-emerald-500/25"
                    style={{ left: `${refStartPct}%`, width: `${refWidthPct}%` }}
                  />
                  <div
                    className={`absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-background ${inRef ? 'bg-emerald-500' : 'bg-amber-500'
                      }`}
                    style={{ left: `${markerPct}%` }}
                  />
                </div>
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span className="inline-flex items-center gap-1.5">
                    <span>
                      Ref {refBand[0]}-{refBand[1]} {config.unit}
                    </span>
                    <span
                      className={`font-medium ${inRef ? 'text-emerald-500' : 'text-amber-500'
                        }`}
                    >
                      · {row.value < refBand[0] ? 'Below ref' : row.value > refBand[1] ? 'Above ref' : 'In ref'}
                    </span>
                  </span>
                  {row.baselineDelta !== null ? (
                    <span>
                      {row.baselineDelta >= 0 ? '+' : ''}
                      {formatNum(row.baselineDelta, config.decimals ?? 1)} {config.unit} vs 14d
                      baseline
                    </span>
                  ) : null}
                </div>
              </div>
            ) : row.baselineDelta !== null ? (
              <div className="text-[11px] text-muted-foreground">
                {row.baselineDelta >= 0 ? '+' : ''}
                {formatNum(row.baselineDelta, config.decimals ?? 1)} {config.unit} vs 14d baseline
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

type SleepStageSourceEntry = {
  sourceId: string;
  label: string;
  color: string;
  nights: SleepNightSummary[];
};

function renderSingleNightScheduleView(entries: SleepStageSourceEntry[]) {
  const nights = entries.flatMap((e) => e.nights);
  if (nights.length === 0) return null;
  const minHour = Math.floor(Math.min(...nights.map((n) => n.startClockHour))) - 1;
  const maxHour = Math.ceil(Math.max(...nights.map((n) => n.endClockHour))) + 1;
  const span = Math.max(1, maxHour - minHour);
  const ticks: number[] = [];
  for (let h = minHour; h <= maxHour; h += 2) ticks.push(h);

  const fmtTime = (ms: number) =>
    new Date(ms).toLocaleTimeString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });

  return (
    <div className="flex flex-col gap-2.5 pt-1">
      {entries.map((entry) => {
        const night = entry.nights[0];
        if (!night) return null;
        const leftPct = Math.max(0, Math.min(100, ((night.startClockHour - minHour) / span) * 100));
        const widthPct = Math.max(
          3,
          Math.min(100 - leftPct, ((night.endClockHour - night.startClockHour) / span) * 100),
        );
        return (
          <div
            key={entry.sourceId}
            className="rounded-lg border border-border/70 bg-muted/20 px-3.5 py-2.5 space-y-2"
          >
            <div className="flex items-baseline justify-between gap-2 text-xs">
              <span className="inline-flex items-center gap-2 font-medium text-foreground">
                <span
                  className="h-2.5 w-2.5 rounded-full"
                  style={{ backgroundColor: entry.color }}
                />
                {entry.label}
                <span className="text-[11px] font-normal text-muted-foreground">
                  · {night.label}
                </span>
              </span>
              <span className="tabular-nums text-[11px] text-muted-foreground">
                <strong className="text-foreground">
                  {fmtTime(night.startMs)} - {fmtTime(night.endMs)}
                </strong>{' '}
                · {formatMinutes(night.asleepMins)} asleep
              </span>
            </div>
            <div className="relative h-4 w-full rounded-md bg-muted/50 overflow-hidden">
              <div
                className="absolute top-0.5 bottom-0.5 rounded"
                style={{
                  left: `${leftPct}%`,
                  width: `${widthPct}%`,
                  backgroundColor: entry.color,
                  opacity: 0.9,
                }}
              />
            </div>
          </div>
        );
      })}
      <div className="flex items-center justify-between px-1 text-[10px] text-muted-foreground tabular-nums">
        {ticks.map((h) => (
          <span key={h}>{formatClockHourLabel(h)}</span>
        ))}
      </div>
    </div>
  );
}

function buildSleepScheduleOption(
  entries: SleepStageSourceEntry[],
  isDark: boolean,
): EChartsOption {
  const axisColor = isDark ? '#94a3b8' : '#64748b';
  const splitLineColor = isDark ? 'rgba(148,163,184,0.12)' : 'rgba(15,23,42,0.08)';
  const tooltipBg = isDark ? '#0f172a' : '#ffffff';
  const tooltipBorder = isDark ? '#334155' : '#e2e8f0';
  const tooltipText = isDark ? '#f8fafc' : '#0f172a';
  const fallbackBarColor = isDark ? '#818cf8' : '#4f46e5';

  const labelStartMs = new Map<string, number>();
  const allNights: SleepNightSummary[] = [];
  for (const entry of entries) {
    for (const n of entry.nights) {
      allNights.push(n);
      const prev = labelStartMs.get(n.label);
      if (prev === undefined || n.startMs < prev) {
        labelStartMs.set(n.label, n.startMs);
      }
    }
  }
  const labels = Array.from(labelStartMs.entries())
    .sort((a, b) => a[1] - b[1])
    .map(([label]) => label);
  const labelIndex = new Map(labels.map((l, i) => [l, i]));

  const minHour = Math.floor(Math.min(...allNights.map((n) => n.startClockHour))) - 1;
  const maxHour = Math.ceil(Math.max(...allNights.map((n) => n.endClockHour))) + 1;
  const multi = entries.length > 1;

  return {
    tooltip: {
      trigger: 'item',
      backgroundColor: tooltipBg,
      borderColor: tooltipBorder,
      textStyle: { color: tooltipText, fontSize: 12 },
      formatter: (params: unknown) => {
        const p = params as { seriesIndex?: number; data?: { night?: SleepNightSummary } };
        const entry = entries[p.seriesIndex ?? 0];
        const night = p.data?.night;
        if (!entry || !night) return '';
        const fmt = (ms: number) =>
          new Date(ms).toLocaleTimeString('en-GB', {
            hour: '2-digit',
            minute: '2-digit',
            hour12: false,
          });
        const header = multi
          ? `<div style="font-weight:600;margin-bottom:4px"><span style="display:inline-block;width:8px;height:8px;border-radius:999px;background:${entry.color};margin-right:6px;"></span>${entry.label} · ${night.label}</div>`
          : `<div style="font-weight:600;margin-bottom:4px">${night.label}</div>`;
        return `<div>
          ${header}
          <div>Bedtime: <strong>${fmt(night.startMs)}</strong></div>
          <div>Wake time: <strong>${fmt(night.endMs)}</strong></div>
          <div style="margin-top:4px;font-size:11px;opacity:0.8">Asleep: ${formatMinutes(night.asleepMins)} · In bed: ${formatMinutes(night.totalBedMins)}</div>
        </div>`;
      },
    },
    legend: multi
      ? {
        top: 0,
        right: 0,
        itemWidth: 10,
        itemHeight: 10,
        textStyle: { color: axisColor, fontSize: 11 },
      }
      : undefined,
    grid: { top: multi ? 28 : 16, right: 16, bottom: 26, left: 48 },
    xAxis: {
      type: 'category',
      data: labels,
      axisLabel: { color: axisColor, fontSize: 11 },
      axisLine: { lineStyle: { color: splitLineColor } },
    },
    yAxis: {
      type: 'value',
      inverse: true,
      min: minHour,
      max: maxHour,
      interval: 2,
      axisLabel: {
        color: axisColor,
        fontSize: 11,
        formatter: (v: number) => formatClockHourLabel(v),
      },
      splitLine: { lineStyle: { color: splitLineColor } },
    },
    series: entries.map((entry, srcIdx) => {
      const color = multi ? entry.color : entry.color || fallbackBarColor;
      return {
        name: entry.label,
        type: 'custom' as const,
        itemStyle: { color },
        renderItem: (_params, api) => {
          const catIndex = api.value(0) as number;
          const startCoord = api.coord([catIndex, api.value(1)]);
          const endCoord = api.coord([catIndex, api.value(2)]);
          const slotWidth = (api.size?.([1, 0]) as number[] | undefined)?.[0] ?? 24;
          const bandWidth = multi
            ? Math.min(18, Math.max(7, (slotWidth * 0.65) / entries.length))
            : Math.min(28, Math.max(10, slotWidth * 0.45));
          const offsetX = multi
            ? (srcIdx - (entries.length - 1) / 2) * (bandWidth + 3)
            : 0;
          const topY = Math.min(startCoord[1], endCoord[1]);
          const height = Math.max(4, Math.abs(endCoord[1] - startCoord[1]));
          return {
            type: 'rect' as const,
            shape: {
              x: startCoord[0] + offsetX - bandWidth / 2,
              y: topY,
              width: bandWidth,
              height,
              r: 5,
            },
            style: {
              fill: color,
              opacity: 0.88,
            },
          };
        },
        data: entry.nights.map((n) => ({
          value: [labelIndex.get(n.label) ?? 0, n.startClockHour, n.endClockHour],
          night: n,
        })),
      };
    }),
  };
}

type WorkoutMarkerRange = {
  startMs: number;
  endMs: number;
  label: string;
  sources: string[];
  preferredSourceId?: string;
};

function getWorkoutGlyph(label: string): string {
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

function buildChartOption(
  group: MetricGroup,
  sourceMap: Map<string, SourceInfo>,
  compareSources: boolean,
  isDark: boolean,
  timeWindow: [number, number],
  workoutMarkers?: WorkoutMarkerRange[],
): EChartsOption {
  const { config, series } = group;
  const axisColor = isDark ? '#94a3b8' : '#64748b';
  const splitLineColor = isDark ? 'rgba(148,163,184,0.12)' : 'rgba(15,23,42,0.08)';
  const tooltipBg = isDark ? '#0f172a' : '#ffffff';
  const tooltipBorder = isDark ? '#334155' : '#e2e8f0';
  const tooltipText = isDark ? '#f8fafc' : '#0f172a';

  if (config.chartKind === 'hypnogram') {
    const primary = pickBestSleepSeries(series);
    const { blocks } = computeSleepBlocks(primary);
    const blockData = blocks.map((b, idx) => ({
      value: [
        b.rowIndex,
        b.startMs,
        b.endMs,
        b.durationMins,
        idx + 1 < blocks.length && blocks[idx + 1].startMs - b.endMs <= 120_000
          ? blocks[idx + 1].rowIndex
          : -1,
      ],
      stage: b.stage,
      itemStyle: { color: SLEEP_STAGE_META[b.stage].color },
    }));

    const chartZoomOption = {
      dataZoom: [
        {
          type: 'inside' as const,
          xAxisIndex: 0,
          filterMode: 'none' as const,
          zoomOnMouseWheel: 'ctrl',
          moveOnMouseMove: true,
          moveOnMouseWheel: false,
          minValueSpan: 1000,
        },
      ],
    };

    return {
      ...chartZoomOption,
      tooltip: {
        trigger: 'item',
        backgroundColor: tooltipBg,
        borderColor: tooltipBorder,
        textStyle: { color: tooltipText, fontSize: 12 },
        formatter: (params: unknown) => {
          const p = params as {
            data?: { value: [number, number, number, number, number]; stage: SleepStage };
          };
          if (!p?.data) return '';
          const [, startMs, endMs, mins] = p.data.value;
          const fmt = (ms: number) =>
            new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
          const meta = SLEEP_STAGE_META[p.data.stage];
          return `<strong>${meta.label}</strong><br/>${fmt(startMs)}-${fmt(endMs)} (${formatMinutes(mins)})`;
        },
      },
      grid: { top: 14, right: 16, bottom: 26, left: 56 },
      xAxis: {
        type: 'time',
        axisLabel: { color: axisColor, fontSize: 11 },
        axisLine: { lineStyle: { color: splitLineColor } },
      },
      yAxis: {
        type: 'category',
        data: ['Deep', 'Light', 'REM', 'Awake'],
        axisLabel: { color: axisColor, fontSize: 11, fontWeight: 600 },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { show: true, lineStyle: { color: splitLineColor } },
      },
      series: [
        {
          type: 'custom',
          renderItem: (_params, api) => {
            const rowIndex = api.value(0) as number;
            const nextRowIndex = api.value(4) as number;
            const start = api.coord([api.value(1), rowIndex]);
            const end = api.coord([api.value(2), rowIndex]);
            const bandHeight = ((api.size?.([0, 1]) as number[] | undefined)?.[1] ?? 28) * 0.56;
            const rectWidth = Math.max(3, end[0] - start[0]);
            const rectNode = {
              type: 'rect' as const,
              shape: {
                x: start[0],
                y: start[1] - bandHeight / 2,
                width: rectWidth,
                height: bandHeight,
                r: 6,
              },
              style: api.style(),
            };

            if (nextRowIndex >= 0 && nextRowIndex !== rowIndex) {
              const nextCoord = api.coord([api.value(2), nextRowIndex]);
              const stageOrder: SleepStage[] = ['deep', 'light', 'rem', 'awake'];
              const currColor = SLEEP_STAGE_META[stageOrder[rowIndex] ?? 'light'].color;
              const nextColor = SLEEP_STAGE_META[stageOrder[nextRowIndex] ?? 'light'].color;
              const topY = Math.min(start[1], nextCoord[1]);
              const bottomY = Math.max(start[1], nextCoord[1]);
              const topColor = start[1] < nextCoord[1] ? currColor : nextColor;
              const bottomColor = start[1] < nextCoord[1] ? nextColor : currColor;
              return {
                type: 'group' as const,
                children: [
                  {
                    type: 'rect' as const,
                    silent: true,
                    shape: {
                      x: end[0] - 2,
                      y: topY,
                      width: 4,
                      height: Math.max(2, bottomY - topY),
                      r: 2,
                    },
                    style: {
                      fill: {
                        type: 'linear' as const,
                        x: 0,
                        y: 0,
                        x2: 0,
                        y2: 1,
                        colorStops: [
                          { offset: 0, color: topColor },
                          { offset: 1, color: bottomColor },
                        ],
                      },
                      opacity: 0.45,
                    },
                  },
                  rectNode,
                ],
              };
            }

            return rectNode;
          },
          encode: { x: [1, 2], y: 0 },
          data: blockData,
        },
      ],
    };
  }

  if (config.chartKind === 'blood_pressure') {
    const primary = series[0];
    const sysPts = primary.points.map((pt) => [new Date(pt.ts).getTime(), pt.value]);
    const diaPts = primary.points
      .filter((pt) => typeof pt.valueSecondary === 'number')
      .map((pt) => [new Date(pt.ts).getTime(), pt.valueSecondary as number]);
    return {
      dataZoom: [
        {
          type: 'inside' as const,
          xAxisIndex: 0,
          filterMode: 'none' as const,
          zoomOnMouseWheel: 'ctrl',
          moveOnMouseMove: true,
          moveOnMouseWheel: false,
          minValueSpan: 1000,
        },
      ],
      tooltip: {
        trigger: 'axis',
        backgroundColor: tooltipBg,
        borderColor: tooltipBorder,
        textStyle: { color: tooltipText, fontSize: 12 },
      },
      legend: {
        top: 0,
        right: 8,
        itemWidth: 12,
        itemHeight: 8,
        textStyle: { color: axisColor, fontSize: 11 },
      },
      grid: { top: 28, right: 16, bottom: 26, left: 42 },
      xAxis: {
        type: 'time',
        min: timeWindow[0],
        max: timeWindow[1],
        axisLabel: { color: axisColor, fontSize: 11 },
        axisLine: { lineStyle: { color: splitLineColor } },
      },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: { color: axisColor, fontSize: 11 },
        splitLine: { lineStyle: { color: splitLineColor } },
      },
      series: [
        {
          name: 'Systolic',
          type: 'line',
          smooth: 0.2,
          symbolSize: 5,
          itemStyle: { color: '#DC2626' },
          lineStyle: { width: 2, color: '#DC2626' },
          data: sysPts,
        },
        {
          name: 'Diastolic',
          type: 'line',
          smooth: 0.2,
          symbolSize: 5,
          itemStyle: { color: '#0A66C2' },
          lineStyle: { width: 2, color: '#0A66C2' },
          data: diaPts,
        },
      ],
    };
  }

  const useCompare = compareSources || series.length === 1;
  const echartsSeries: SeriesOption[] = [];

  if (useCompare) {
    for (const s of series) {
      const src = sourceMap.get(s.sourceId);
      const color = getSourceColor(s.sourceId, src?.color);
      const rawPts: Array<[number, number]> = s.points
        .map((pt): [number, number] => [new Date(pt.ts).getTime(), pt.value])
        .sort((a, b) => a[0] - b[0]);

      if (config.chartKind === 'bar') {
        echartsSeries.push({
          name: src?.label ?? s.sourceId,
          type: 'bar',
          barMaxWidth: 22,
          itemStyle: { color, borderRadius: [4, 4, 0, 0] },
          data: rawPts,
        });
      } else {
        echartsSeries.push({
          name: src?.label ?? s.sourceId,
          type: 'line',
          smooth: 0.25,
          connectNulls: false,
          showSymbol: rawPts.length <= 20,
          symbolSize: 5,
          itemStyle: { color },
          lineStyle: { width: 2, color },
          areaStyle: series.length === 1 ? { color, opacity: 0.08 } : undefined,
          data: insertGapsForLine(rawPts),
          markArea:
            config.referenceBand && series.indexOf(s) === 0
              ? {
                silent: true,
                itemStyle: {
                  color: isDark ? 'rgba(34,197,94,0.06)' : 'rgba(34,197,94,0.07)',
                },
                data: [[{ yAxis: config.referenceBand[0] }, { yAxis: config.referenceBand[1] }]],
              }
              : undefined,
        });
      }
    }
  } else {
    const combined = combineSeriesPoints(series);
    const primaryColor = '#0A66C2';
    echartsSeries.push({
      name: 'Combined',
      type: config.chartKind === 'bar' ? 'bar' : 'line',
      smooth: config.chartKind === 'line' ? 0.25 : undefined,
      barMaxWidth: 24,
      showSymbol: combined.length <= 20,
      itemStyle: {
        color: primaryColor,
        borderRadius: config.chartKind === 'bar' ? [4, 4, 0, 0] : undefined,
      },
      lineStyle: config.chartKind === 'line' ? { width: 2.2, color: primaryColor } : undefined,
      areaStyle: config.chartKind === 'line' ? { color: primaryColor, opacity: 0.09 } : undefined,
      data: combined,
    });
  }

  const WORKOUT_PROXIMITY_MS = 60 * 60_000;
  const relevantWorkouts = (() => {
    if (config.chartKind !== 'line' || !workoutMarkers || workoutMarkers.length === 0) {
      return [] as Array<{ marker: WorkoutMarkerRange; origIdx: number }>;
    }
    const allTsMs: number[] = [];
    for (const s of series) {
      for (const p of s.points) {
        const ms = new Date(p.ts).getTime();
        if (Number.isFinite(ms)) allTsMs.push(ms);
      }
    }
    if (allTsMs.length < 2) return [];
    const matched: Array<{ marker: WorkoutMarkerRange; origIdx: number }> = [];
    for (let i = 0; i < workoutMarkers.length; i++) {
      const w = workoutMarkers[i];
      const lo = w.startMs - WORKOUT_PROXIMITY_MS;
      const hi = w.endMs + WORKOUT_PROXIMITY_MS;
      if (allTsMs.some((t) => t >= lo && t <= hi)) {
        matched.push({ marker: w, origIdx: i });
      }
    }
    return matched;
  })();

  if (relevantWorkouts.length > 0) {
    const bandFill = isDark ? 'rgba(56, 189, 248, 0.08)' : 'rgba(2, 132, 199, 0.08)';
    const barFill = isDark ? 'rgba(56, 189, 248, 0.85)' : 'rgba(2, 132, 199, 0.85)';
    const badgeBg = isDark ? 'rgba(15, 23, 42, 0.92)' : 'rgba(255, 255, 255, 0.94)';
    const badgeBorder = isDark ? 'rgba(56, 189, 248, 0.55)' : 'rgba(2, 132, 199, 0.45)';
    const labelColor = isDark ? 'rgba(186, 230, 253, 0.95)' : 'rgba(3, 105, 161, 0.95)';
    const markerData = relevantWorkouts.map(({ marker, origIdx }) => [marker.startMs, marker.endMs, origIdx]);
    const labels = workoutMarkers!.map((w) => w.label);
    const glyphs = workoutMarkers!.map((w) => getWorkoutGlyph(w.label));
    let lastGlyphX = -Infinity;

    echartsSeries.push({
      name: '__workout_markers__',
      type: 'custom',
      silent: false,
      cursor: 'pointer',
      z: 6,
      legendHoverLink: false,
      tooltip: { show: false },
      clip: false,
      encode: { x: [0, 1], y: -1 },
      renderItem: (params, api) => {
        if (params.dataIndex === 0) lastGlyphX = -Infinity;
        const startMs = api.value(0) as number;
        const endMs = api.value(1) as number;
        const idx = api.value(2) as number;
        const coordSys = params.coordSys as unknown as {
          x: number;
          y: number;
          width: number;
          height: number;
        };
        if (!coordSys) return null;
        const x1 = api.coord([startMs, 0])[0];
        const x2 = api.coord([endMs, 0])[0];
        const left = Math.max(coordSys.x, Math.min(x1, x2));
        const right = Math.min(coordSys.x + coordSys.width, Math.max(x1, x2));
        if (right < coordSys.x || left > coordSys.x + coordSys.width) return null;
        const width = Math.max(3, right - left);
        const centerX = left + width / 2;
        const bottomY = coordSys.y + coordSys.height;

        const children: Array<Record<string, unknown>> = [
          {
            type: 'rect',
            shape: {
              x: left,
              y: coordSys.y,
              width,
              height: coordSys.height,
            },
            style: { fill: bandFill },
          },
          {
            type: 'rect',
            shape: {
              x: left,
              y: bottomY - 4,
              width,
              height: 4,
              r: 2,
            },
            style: { fill: barFill },
          },
        ];

        const glyph = glyphs[idx] ?? '⚡';
        const label = labels[idx] ?? 'Workout';

        // Draw sport symbol badge along the x-axis
        if (centerX - lastGlyphX >= 18) {
          lastGlyphX = centerX;
          if (width >= 60) {
            const pillW = Math.min(width, 96);
            children.push(
              {
                type: 'rect',
                shape: {
                  x: centerX - pillW / 2,
                  y: bottomY - 21,
                  width: pillW,
                  height: 15,
                  r: 7,
                },
                style: { fill: badgeBg, stroke: badgeBorder, lineWidth: 1 },
              },
              {
                type: 'text',
                style: {
                  text: `${glyph} ${label}`,
                  x: centerX,
                  y: bottomY - 13.5,
                  fill: labelColor,
                  font: '500 10px sans-serif',
                  textAlign: 'center',
                  textVerticalAlign: 'middle',
                  width: pillW - 8,
                  overflow: 'truncate',
                },
              },
            );
          } else {
            children.push(
              {
                type: 'circle',
                shape: {
                  cx: centerX,
                  cy: bottomY - 13,
                  r: 8,
                },
                style: { fill: badgeBg, stroke: badgeBorder, lineWidth: 1 },
              },
              {
                type: 'text',
                style: {
                  text: glyph,
                  x: centerX,
                  y: bottomY - 12.5,
                  font: '10px sans-serif',
                  textAlign: 'center',
                  textVerticalAlign: 'middle',
                },
              },
            );
          }
        }

        return { type: 'group', children } as never;
      },
      data: markerData,
    });
  }

  return {
    dataZoom: [
      {
        type: 'inside' as const,
        xAxisIndex: 0,
        filterMode: 'none' as const,
        zoomOnMouseWheel: 'ctrl',
        moveOnMouseMove: true,
        moveOnMouseWheel: false,
        minValueSpan: 1000,
      },
    ],
    tooltip: {
      trigger: 'axis',
      confine: true,
      transitionDuration: 0,
      backgroundColor: tooltipBg,
      borderColor: tooltipBorder,
      textStyle: { color: tooltipText, fontSize: 12 },
      extraCssText: 'box-shadow: 0 8px 24px rgba(0,0,0,0.35);',
      formatter:
        config.chartKind === 'line' && workoutMarkers && workoutMarkers.length > 0
          ? (params: unknown) => {
            const items = (Array.isArray(params) ? params : [params]) as Array<{
              seriesName?: string;
              marker?: string;
              value?: [number, number] | number;
              axisValue?: number;
            }>;
            const dataItems = items.filter((it) => it.seriesName !== '__workout_markers__');
            const tsMs =
              typeof items[0]?.axisValue === 'number'
                ? items[0].axisValue
                : Array.isArray(dataItems[0]?.value)
                  ? dataItems[0].value[0]
                  : Number.NaN;
            const header = Number.isFinite(tsMs)
              ? new Date(tsMs).toLocaleString('sv-SE', { hour12: false }).slice(0, 19)
              : '';
            const rows = dataItems.flatMap((it) => {
              const rawVal = Array.isArray(it.value) ? it.value[1] : it.value;
              if (typeof rawVal !== 'number' || !Number.isFinite(rawVal)) {
                return [];
              }
              let formatted: string;
              if (config.unit === 'min' && rawVal >= 60) {
                formatted = formatMinutes(rawVal);
              } else {
                const dec = config.decimals ?? 1;
                const unit = config.unit ? ` ${config.unit}` : '';
                formatted = `${formatNum(rawVal, dec)}${unit}`;
              }
              return [
                `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px"><span>${it.marker ?? ''}${it.seriesName ?? ''}</span><strong>${formatted}</strong></div>`,
              ];
            });
            const activeWorkout = Number.isFinite(tsMs)
              ? relevantWorkouts.find(({ marker: w }) => tsMs >= w.startMs && tsMs <= w.endMs)?.marker
              : undefined;
            const workoutFooter = activeWorkout
              ? (() => {
                const fmtT = (ms: number) =>
                  new Date(ms).toLocaleTimeString('en-GB', {
                    hour: '2-digit',
                    minute: '2-digit',
                    hour12: false,
                  });
                const durMins = Math.max(1, (activeWorkout.endMs - activeWorkout.startMs) / 60_000);
                const srcText =
                  activeWorkout.sources.length > 0
                    ? ` · ${activeWorkout.sources.join(', ')}`
                    : '';
                return `<div style="margin-top:6px;padding-top:5px;border-top:1px solid ${tooltipBorder};color:${isDark ? '#38bdf8' : '#0284c7'};font-size:11px">${getWorkoutGlyph(activeWorkout.label)} <strong>${activeWorkout.label}</strong> · ${fmtT(activeWorkout.startMs)}-${fmtT(activeWorkout.endMs)} (${formatMinutes(durMins)})${srcText}<div style="opacity:0.75;font-size:10px">Click marker to open in Activity</div></div>`;
              })()
              : '';
            if (rows.length === 0 && !workoutFooter) {
              return '';
            }
            return `<div style="font-size:12px"><div style="margin-bottom:4px;opacity:0.75">${header}</div>${rows.join('')}${workoutFooter}</div>`;
          }
          : undefined,
      valueFormatter: (val) => {
        if (typeof val !== 'number' || !Number.isFinite(val)) return String(val ?? '-');
        if (config.unit === 'min' && val >= 60) {
          return formatMinutes(val);
        }
        const dec = config.decimals ?? 1;
        const unit = config.unit ? ` ${config.unit}` : '';
        return `${formatNum(val, dec)}${unit}`;
      },
    },
    legend:
      echartsSeries.filter((s) => s.name !== '__workout_markers__').length > 1
        ? {
          top: 0,
          right: 8,
          itemWidth: 12,
          itemHeight: 8,
          textStyle: { color: axisColor, fontSize: 11 },
          data: echartsSeries
            .map((s) => s.name)
            .filter((n): n is string => typeof n === 'string' && n !== '__workout_markers__'),
        }
        : undefined,
    grid: {
      top: echartsSeries.filter((s) => s.name !== '__workout_markers__').length > 1 ? 28 : 14,
      right: 16,
      bottom: 26,
      left: 44,
    },
    xAxis: {
      type: 'time',
      min: timeWindow[0],
      max: timeWindow[1],
      axisLabel: { color: axisColor, fontSize: 11 },
      axisLine: { lineStyle: { color: splitLineColor } },
    },
    yAxis: {
      type: 'value',
      scale: config.chartKind !== 'bar',
      axisLabel: { color: axisColor, fontSize: 11 },
      splitLine: { lineStyle: { color: splitLineColor } },
    },
    series: echartsSeries,
  };
}

function isMidnightSummaryPoint(ts: string): boolean {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return false;
  const isUtcMidnight =
    d.getUTCHours() === 0 && d.getUTCMinutes() === 0 && d.getUTCSeconds() === 0;
  const isLocalMidnight =
    d.getHours() === 0 && d.getMinutes() === 0 && d.getSeconds() === 0;
  return isUtcMidnight || isLocalMidnight;
}

function toLocalDayKey(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function formatDayKeyLabel(dayKey: string): string {
  const [y, m, d] = dayKey.split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1).toLocaleDateString('en-GB', {
    day: '2-digit',
    month: 'short',
  });
}

type DayCumulativeAggregation = {
  total: number;
  isDailySummaryOnly: boolean;
  excludeMidnightFromHourly: boolean;
};

function aggregateCumulativeDay(points: MetricSeries['points'][number][]): DayCumulativeAggregation {
  const midnight: MetricSeries['points'][number][] = [];
  const intraday: MetricSeries['points'][number][] = [];
  for (const pt of points) {
    if (isMidnightSummaryPoint(pt.ts)) midnight.push(pt);
    else intraday.push(pt);
  }
  if (intraday.length === 0) {
    const total = midnight.length > 0 ? Math.max(...midnight.map((p) => p.value)) : 0;
    return { total, isDailySummaryOnly: true, excludeMidnightFromHourly: true };
  }
  const intradaySum = intraday.reduce((sum, p) => sum + p.value, 0);
  if (midnight.length === 0) {
    return { total: intradaySum, isDailySummaryOnly: false, excludeMidnightFromHourly: false };
  }
  const midnightMax = Math.max(...midnight.map((p) => p.value));
  // If midnight point looks like a daily summary overlapping intraday epochs take the max instead of summing to avoid double counting
  if (midnightMax >= intradaySum * 0.4) {
    return {
      total: Math.max(midnightMax, intradaySum),
      isDailySummaryOnly: false,
      excludeMidnightFromHourly: true,
    };
  }
  const midnightSum = midnight.reduce((sum, p) => sum + p.value, 0);
  return {
    total: midnightSum + intradaySum,
    isDailySummaryOnly: false,
    excludeMidnightFromHourly: false,
  };
}

type CumulativeChartResult = {
  option: EChartsOption;
  effectiveMode: 'daily' | 'hourly';
  hasAnyIntraday: boolean;
  dailyOnlyBadges: Array<{ sourceId: string; label: string; color: string; total: number }>;
};

function buildCumulativeBarOption(
  group: MetricGroup,
  sourceMap: Map<string, SourceInfo>,
  compareSources: boolean,
  isDark: boolean,
  requestedMode: 'daily' | 'hourly',
): CumulativeChartResult {
  const { config, series } = group;
  const axisColor = isDark ? '#94a3b8' : '#64748b';
  const splitLineColor = isDark ? 'rgba(148,163,184,0.12)' : 'rgba(15,23,42,0.08)';
  const tooltipBg = isDark ? '#0f172a' : '#ffffff';
  const tooltipBorder = isDark ? '#334155' : '#e2e8f0';
  const tooltipText = isDark ? '#f8fafc' : '#0f172a';
  const decimals = config.decimals ?? 0;

  // Group every source points by local calendar day and aggregate each day
  const perSourceDays = series.map((s) => {
    const byDay = new Map<string, MetricSeries['points'][number][]>();
    for (const pt of s.points) {
      const d = new Date(pt.ts);
      if (Number.isNaN(d.getTime())) continue;
      const key = toLocalDayKey(d);
      const list = byDay.get(key) ?? [];
      list.push(pt);
      byDay.set(key, list);
    }
    const dayAgg = new Map<string, DayCumulativeAggregation>();
    for (const [dayKey, pts] of byDay.entries()) {
      dayAgg.set(dayKey, aggregateCumulativeDay(pts));
    }
    const src = sourceMap.get(s.sourceId);
    return {
      sourceId: s.sourceId,
      label: src?.label ?? s.sourceId,
      color: getSourceColor(s.sourceId, src?.color),
      byDay,
      dayAgg,
    };
  });

  // Check if any source actually has intraday points for hourly mode
  const dailyOnlyBadges: Array<{ sourceId: string; label: string; color: string; total: number }> =
    [];
  const hasAnyIntraday = perSourceDays.some((entry) =>
    Array.from(entry.dayAgg.values()).some((agg) => !agg.isDailySummaryOnly),
  );
  const effectiveMode: 'daily' | 'hourly' =
    requestedMode === 'hourly' && hasAnyIntraday ? 'hourly' : 'daily';

  const useCompare = compareSources || series.length === 1;

  if (effectiveMode === 'hourly') {
    const hourKeysSet = new Set<string>();
    const hourMapBySource = new Map<string, Map<string, number>>();
    const distinctDays = new Set<string>();

    for (const entry of perSourceDays) {
      const hourMap = new Map<string, number>();
      let hasIntradayForSource = false;
      let latestDailyTotal = 0;
      let latestDayKey = '';

      for (const [dayKey, pts] of entry.byDay.entries()) {
        const agg = entry.dayAgg.get(dayKey);
        if (!agg) continue;
        if (dayKey >= latestDayKey) {
          latestDayKey = dayKey;
          latestDailyTotal = agg.total;
        }
        if (agg.isDailySummaryOnly) continue;
        hasIntradayForSource = true;
        for (const pt of pts) {
          if (agg.excludeMidnightFromHourly && isMidnightSummaryPoint(pt.ts)) continue;
          const d = new Date(pt.ts);
          const hKey = `${dayKey} ${String(d.getHours()).padStart(2, '0')}:00`;
          distinctDays.add(dayKey);
          hourKeysSet.add(hKey);
          hourMap.set(hKey, (hourMap.get(hKey) ?? 0) + pt.value);
        }
      }

      if (!hasIntradayForSource && latestDailyTotal > 0) {
        dailyOnlyBadges.push({
          sourceId: entry.sourceId,
          label: entry.label,
          color: entry.color,
          total: latestDailyTotal,
        });
      } else {
        hourMapBySource.set(entry.sourceId, hourMap);
      }
    }

    const sortedHours = Array.from(hourKeysSet).sort();
    const multiDay = distinctDays.size > 1;
    const xLabels = sortedHours.map((k) => {
      const [dayKey, hhmm] = k.split(' ');
      return multiDay ? `${formatDayKeyLabel(dayKey)} ${hhmm}` : hhmm;
    });

    const echartsSeries: SeriesOption[] = [];
    if (useCompare) {
      for (const entry of perSourceDays) {
        const hourMap = hourMapBySource.get(entry.sourceId);
        if (!hourMap) continue;
        echartsSeries.push({
          name: entry.label,
          type: 'bar',
          barMaxWidth: 20,
          itemStyle: { color: entry.color, borderRadius: [4, 4, 0, 0] },
          data: sortedHours.map((k) => {
            const v = hourMap.get(k);
            return v !== undefined ? Number(v.toFixed(decimals)) : null;
          }),
        });
      }
    } else {
      echartsSeries.push({
        name: 'Combined',
        type: 'bar',
        barMaxWidth: 22,
        itemStyle: { color: '#0A66C2', borderRadius: [4, 4, 0, 0] },
        data: sortedHours.map((k) => {
          const vals: number[] = [];
          for (const hm of hourMapBySource.values()) {
            const v = hm.get(k);
            if (v !== undefined) vals.push(v);
          }
          if (vals.length === 0) return null;
          const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
          return Number(avg.toFixed(decimals));
        }),
      });
    }

    return {
      effectiveMode: 'hourly',
      hasAnyIntraday: true,
      dailyOnlyBadges,
      option: {
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'shadow' },
          backgroundColor: tooltipBg,
          borderColor: tooltipBorder,
          textStyle: { color: tooltipText, fontSize: 12 },
          valueFormatter: (val) =>
            typeof val === 'number'
              ? `${formatNum(val, decimals)}${config.unit ? ` ${config.unit}` : ''}`
              : '—',
        },
        legend:
          echartsSeries.length > 1
            ? {
              top: 0,
              right: 8,
              itemWidth: 10,
              itemHeight: 8,
              textStyle: { color: axisColor, fontSize: 11 },
            }
            : undefined,
        grid: { top: echartsSeries.length > 1 ? 30 : 14, right: 16, bottom: 26, left: 48 },
        xAxis: {
          type: 'category',
          data: xLabels,
          axisLabel: { color: axisColor, fontSize: 11 },
          axisLine: { lineStyle: { color: splitLineColor } },
        },
        yAxis: {
          type: 'value',
          axisLabel: { color: axisColor, fontSize: 11 },
          splitLine: { lineStyle: { color: splitLineColor } },
        },
        series: echartsSeries,
      },
    };
  }

  // Daily mode
  const allDayKeys = Array.from(
    new Set(perSourceDays.flatMap((entry) => Array.from(entry.dayAgg.keys()))),
  ).sort();
  const xLabels = allDayKeys.map(formatDayKeyLabel);

  const echartsSeries: SeriesOption[] = [];
  if (useCompare) {
    for (const entry of perSourceDays) {
      echartsSeries.push({
        name: entry.label,
        type: 'bar',
        barMaxWidth: 22,
        itemStyle: { color: entry.color, borderRadius: [4, 4, 0, 0] },
        data: allDayKeys.map((dayKey) => {
          const agg = entry.dayAgg.get(dayKey);
          return agg ? Number(agg.total.toFixed(decimals)) : null;
        }),
      });
    }
  } else {
    echartsSeries.push({
      name: 'Combined',
      type: 'bar',
      barMaxWidth: 26,
      itemStyle: { color: '#0A66C2', borderRadius: [4, 4, 0, 0] },
      data: allDayKeys.map((dayKey) => {
        const vals = perSourceDays
          .map((entry) => entry.dayAgg.get(dayKey)?.total)
          .filter((v): v is number => typeof v === 'number');
        if (vals.length === 0) return null;
        const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
        return Number(avg.toFixed(decimals));
      }),
    });
  }

  return {
    effectiveMode: 'daily',
    hasAnyIntraday,
    dailyOnlyBadges: [],
    option: {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: tooltipBg,
        borderColor: tooltipBorder,
        textStyle: { color: tooltipText, fontSize: 12 },
        valueFormatter: (val) =>
          typeof val === 'number'
            ? `${formatNum(val, decimals)}${config.unit ? ` ${config.unit}` : ''}`
            : '—',
      },
      legend:
        echartsSeries.length > 1
          ? {
            top: 0,
            right: 8,
            itemWidth: 10,
            itemHeight: 8,
            textStyle: { color: axisColor, fontSize: 11 },
          }
          : undefined,
      grid: { top: echartsSeries.length > 1 ? 30 : 14, right: 16, bottom: 26, left: 52 },
      xAxis: {
        type: 'category',
        data: xLabels,
        axisLabel: { color: axisColor, fontSize: 11 },
        axisLine: { lineStyle: { color: splitLineColor } },
      },
      yAxis: {
        type: 'value',
        axisLabel: { color: axisColor, fontSize: 11 },
        splitLine: { lineStyle: { color: splitLineColor } },
      },
      series: echartsSeries,
    },
  };
}

function aggregateSleepDurationByNight(points: MetricSeries['points']): {
  nights: Array<{
    dayKey: string;
    label: string;
    totalHours: number;
    segmentCount: number;
    sortMs: number;
  }>;
  hasMultiSegmentNight: boolean;
} {
  const valid = points
    .map((pt) => ({ tsMs: new Date(pt.ts).getTime(), val: pt.value }))
    .filter((p) => Number.isFinite(p.tsMs) && Number.isFinite(p.val) && p.val > 0)
    .sort((a, b) => a.tsMs - b.tsMs);

  if (valid.length === 0) return { nights: [], hasMultiSegmentNight: false };

  const GAP_MS = 3 * 3_600_000;
  const clusters: Array<{ startMs: number; endMs: number; totalHours: number; count: number }> = [];
  for (const p of valid) {
    const segEnd = p.tsMs + p.val * 3_600_000;
    const last = clusters[clusters.length - 1];
    if (last && p.tsMs - last.endMs <= GAP_MS) {
      last.endMs = Math.max(last.endMs, segEnd);
      last.totalHours += p.val;
      last.count += 1;
    } else {
      clusters.push({ startMs: p.tsMs, endMs: segEnd, totalHours: p.val, count: 1 });
    }
  }

  // Merge clusters that belong to the same wake-up calendar day
  const byDay = new Map<
    string,
    { label: string; totalHours: number; segmentCount: number; sortMs: number }
  >();
  for (const c of clusters) {
    const wakeDate = new Date(c.endMs);
    const dayKey = toLocalDayKey(wakeDate);
    const label = wakeDate.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
    const existing = byDay.get(dayKey);
    if (existing) {
      existing.totalHours += c.totalHours;
      existing.segmentCount += c.count;
    } else {
      byDay.set(dayKey, {
        label,
        totalHours: c.totalHours,
        segmentCount: c.count,
        sortMs: c.endMs,
      });
    }
  }

  const nights = Array.from(byDay.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([dayKey, entry]) => ({
      dayKey,
      label: entry.label,
      totalHours: Math.round(entry.totalHours * 100) / 100,
      segmentCount: entry.segmentCount,
      sortMs: entry.sortMs,
    }));

  const hasMultiSegmentNight = nights.some((n) => n.segmentCount > 1);
  return { nights, hasMultiSegmentNight };
}

function buildSleepNightlyBarOption(
  group: MetricGroup,
  sourceMap: Map<string, SourceInfo>,
  compareSources: boolean,
  isDark: boolean,
): { option: EChartsOption; hasRawSegments: boolean } {
  const axisColor = isDark ? '#9ca3af' : '#6b7280';
  const splitLineColor = isDark ? 'rgba(255,255,255,0.06)' : 'rgba(15,23,42,0.08)';
  const tooltipBg = isDark ? 'rgba(15,23,42,0.96)' : 'rgba(255,255,255,0.98)';
  const tooltipBorder = isDark ? 'rgba(148,163,184,0.22)' : 'rgba(15,23,42,0.12)';
  const tooltipText = isDark ? '#f1f5f9' : '#0f172a';

  const activeSeries =
    compareSources || group.series.length <= 1 ? group.series : [group.series[0]];

  let hasRawSegments = false;
  const allDays = new Map<string, string>();
  const perSource = activeSeries.map((s) => {
    const agg = aggregateSleepDurationByNight(s.points);
    if (agg.hasMultiSegmentNight) hasRawSegments = true;
    const byDay = new Map<string, { totalHours: number; segmentCount: number }>();
    for (const n of agg.nights) {
      allDays.set(n.dayKey, n.label);
      byDay.set(n.dayKey, { totalHours: n.totalHours, segmentCount: n.segmentCount });
    }
    const src = sourceMap.get(s.sourceId);
    return {
      sourceId: s.sourceId,
      label: src?.label ?? s.sourceId,
      color: getSourceColor(s.sourceId, src?.color),
      byDay,
    };
  });

  const sortedDayKeys = Array.from(allDays.keys()).sort();
  const xLabels = sortedDayKeys.map((k) => allDays.get(k) ?? k);
  const refBand = group.config.referenceBand;

  const echartsSeries: SeriesOption[] = perSource.map((src, idx) => ({
    name: src.label,
    type: 'bar',
    barMaxWidth: 28,
    itemStyle: { color: src.color, borderRadius: [4, 4, 0, 0] },
    data: sortedDayKeys.map((dk) => {
      const entry = src.byDay.get(dk);
      return entry ? entry.totalHours : null;
    }),
    markArea:
      idx === 0 && refBand
        ? {
          silent: true,
          itemStyle: {
            color: isDark ? 'rgba(34, 197, 94, 0.08)' : 'rgba(34, 197, 94, 0.09)',
          },
          data: [[{ yAxis: refBand[0] }, { yAxis: refBand[1] }]],
        }
        : undefined,
  }));

  return {
    hasRawSegments,
    option: {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: tooltipBg,
        borderColor: tooltipBorder,
        textStyle: { color: tooltipText, fontSize: 12 },
        valueFormatter: (val) =>
          typeof val === 'number' ? `${formatNum(val, 1)} h` : '—',
      },
      legend:
        echartsSeries.length > 1
          ? {
            top: 0,
            right: 8,
            itemWidth: 10,
            itemHeight: 8,
            textStyle: { color: axisColor, fontSize: 11 },
          }
          : undefined,
      grid: { top: echartsSeries.length > 1 ? 30 : 14, right: 16, bottom: 26, left: 46 },
      xAxis: {
        type: 'category',
        data: xLabels,
        axisLabel: { color: axisColor, fontSize: 11 },
        axisLine: { lineStyle: { color: splitLineColor } },
      },
      yAxis: {
        type: 'value',
        name: 'h',
        nameTextStyle: { color: axisColor, fontSize: 11 },
        axisLabel: { color: axisColor, fontSize: 11 },
        splitLine: { lineStyle: { color: splitLineColor } },
      },
      series: echartsSeries,
    },
  };
}

function summarizeGroup(group: MetricGroup) {
  const allPoints = group.series.flatMap((s) => s.points);
  if (allPoints.length === 0) return null;
  const sorted = [...allPoints].sort(
    (a, b) => new Date(a.ts).getTime() - new Date(b.ts).getTime(),
  );
  const latest = sorted[sorted.length - 1];

  const baselines = group.series
    .map((s) => s.baselineMean)
    .filter((v): v is number => typeof v === 'number');
  const baseline =
    baselines.length > 0 ? baselines.reduce((a, b) => a + b, 0) / baselines.length : undefined;

  if (group.config.metric === 'SLEEP_DURATION') {
    const nightlyTotals: number[] = [];
    for (const s of group.series) {
      const agg = aggregateSleepDurationByNight(s.points);
      for (const n of agg.nights) {
        nightlyTotals.push(n.totalHours);
      }
    }
    if (nightlyTotals.length > 0) {
      const mean = nightlyTotals.reduce((a, b) => a + b, 0) / nightlyTotals.length;
      const min = Math.min(...nightlyTotals);
      const max = Math.max(...nightlyTotals);
      const delta = baseline !== undefined ? mean - baseline : undefined;
      return {
        primaryValue: mean,
        secondaryLatest: latest.valueSecondary,
        mean,
        min,
        max,
        baseline,
        delta,
        latestTs: latest.ts,
      };
    }
  }

  if (group.config.kpiMode === 'daily_sum') {
    const dailyTotals: number[] = [];
    for (const s of group.series) {
      const byDay = new Map<string, MetricSeries['points'][number][]>();
      for (const pt of s.points) {
        const d = new Date(pt.ts);
        if (Number.isNaN(d.getTime())) continue;
        const key = toLocalDayKey(d);
        const list = byDay.get(key) ?? [];
        list.push(pt);
        byDay.set(key, list);
      }
      for (const pts of byDay.values()) {
        dailyTotals.push(aggregateCumulativeDay(pts).total);
      }
    }
    if (dailyTotals.length > 0) {
      const mean = dailyTotals.reduce((a, b) => a + b, 0) / dailyTotals.length;
      const min = Math.min(...dailyTotals);
      const max = Math.max(...dailyTotals);
      const delta = baseline !== undefined ? mean - baseline : undefined;
      return {
        primaryValue: mean,
        secondaryLatest: latest.valueSecondary,
        mean,
        min,
        max,
        baseline,
        delta,
        count: allPoints.length,
      };
    }
  }

  const values = sorted.map((p) => p.value);
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const min = Math.min(...values);
  const max = Math.max(...values);

  const primaryValue = group.config.kpiMode === 'latest' ? latest.value : mean;
  const delta = baseline !== undefined ? primaryValue - baseline : undefined;

  return {
    primaryValue,
    secondaryLatest: latest.valueSecondary,
    mean,
    min,
    max,
    baseline,
    delta,
    count: allPoints.length,
  };
}

function computeAgeYears(birthDate: string): number | null {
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

function loadSelectedSources(key: string): string[] {
  const raw = loadSessionValue<unknown>(key, []);
  if (Array.isArray(raw)) {
    return raw.filter((v): v is string => typeof v === 'string' && v.length > 0 && v !== 'all');
  }
  if (typeof raw === 'string' && raw.length > 0 && raw !== 'all') {
    return [raw];
  }
  return [];
}

export function PatientDashboard({
  data,
  patientMeta,
  storageScope,
  rangeDays,
  onRangeDaysChange,
  customRange,
  onCustomRangeChange,
  onJumpToLatest,
  jumpingToLatest = false,
  liveMode = false,
  onLiveModeChange,
  onZoomRangeChange,
  fullResolution = false,
  onFullResolutionChange,
  onRefresh,
  onSaveNotes,
  grafanaUrl,
  sidebarFooter,
}: PatientDashboardProps) {
  const { isDark } = useTheme();
  const sourceStorageKey = storageScope
    ? `wearables.dashboard.case.${storageScope}.source`
    : 'wearables.dashboard.source';
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>(() =>
    loadSelectedSources(sourceStorageKey),
  );
  const [compareSources, setCompareSources] = useState<boolean>(() =>
    loadSessionValue<boolean>('wearables.dashboard.compareSources', true),
  );
  const [activeTab, setActiveTab] = useState<ActiveTab>(() =>
    loadSessionValue<ActiveTab>('wearables.dashboard.activeTab', 'overview'),
  );

  useEffect(() => {
    setSelectedSourceIds(loadSelectedSources(sourceStorageKey));
  }, [sourceStorageKey]);

  useEffect(() => {
    saveSessionValue(sourceStorageKey, selectedSourceIds);
  }, [sourceStorageKey, selectedSourceIds]);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.compareSources', compareSources);
  }, [compareSources]);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.activeTab', activeTab);
  }, [activeTab]);

  // Custom date range state (does not fetch until explicitly applied)
  const [customRangeOpen, setCustomRangeOpen] = useState<boolean>(Boolean(customRange));
  const [customFrom, setCustomFrom] = useState<string>(() =>
    toDatetimeLocalInput(
      customRange?.start ?? new Date(Date.now() - rangeDays * 86400_000),
    ),
  );
  const [customTo, setCustomTo] = useState<string>(() =>
    toDatetimeLocalInput(customRange?.end ?? new Date()),
  );
  const [customEndLive, setCustomEndLive] = useState<boolean>(false);
  const [selectedSleepNightIdx, setSelectedSleepNightIdx] = useState<number | null>(null);
  const [sleepDurationView, setSleepDurationView] = useState<SleepDurationViewMode>('stages');
  const [sleepSegmentView, setSleepSegmentView] = useState<SleepSegmentViewMode>('nightly');
  const [selectedSleepStageSourceId, setSelectedSleepStageSourceId] = useState<string | null>(null);
  const [cumulativeViewMode, setCumulativeViewMode] = useState<CumulativeViewMode>('auto');
  const [showZoomControls, setShowZoomControls] = useState<boolean>(false);
  const [showWorkoutMarkers, setShowWorkoutMarkers] = useState<boolean>(() =>
    loadSessionValue<boolean>('wearables.dashboard.showWorkoutMarkers', true),
  );
  const [focusedWorkout, setFocusedWorkout] = useState<{
    startMs: number;
    sourceId?: string;
    label?: string;
    nonce: number;
  } | null>(null);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.showWorkoutMarkers', showWorkoutMarkers);
  }, [showWorkoutMarkers]);

  // User-defined range presets & sliding window step
  const [customPresets, setCustomPresets] = useState<RangePreset[]>(() => loadCustomRangePresets());
  const [presetMenuOpen, setPresetMenuOpen] = useState<boolean>(false);
  const [newPresetAmount, setNewPresetAmount] = useState<string>('6');
  const [newPresetUnit, setNewPresetUnit] = useState<'h' | 'd'>('h');
  const [windowStep, setWindowStep] = useState<WindowStepConfig>(() => {
    const saved = loadSessionValue<WindowStepConfig | string>('wearables.dashboard.windowStep', {
      label: '1h',
      ms: 3600_000,
    });
    if (saved && typeof saved === 'object' && typeof saved.label === 'string') {
      return saved;
    }
    return { label: '1h', ms: 3600_000 };
  });
  const [stepMenuOpen, setStepMenuOpen] = useState<boolean>(false);
  const [customStepAmount, setCustomStepAmount] = useState<string>('2');
  const [customStepUnit, setCustomStepUnit] = useState<'m' | 'h' | 'd'>('h');
  const presetMenuRef = useRef<HTMLDivElement | null>(null);
  const stepMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    saveCustomRangePresets(customPresets);
  }, [customPresets]);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.windowStep', windowStep);
  }, [windowStep]);

  useEffect(() => {
    if (!presetMenuOpen && !stepMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (presetMenuOpen && presetMenuRef.current && !presetMenuRef.current.contains(target)) {
        setPresetMenuOpen(false);
      }
      if (stepMenuOpen && stepMenuRef.current && !stepMenuRef.current.contains(target)) {
        setStepMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [presetMenuOpen, stepMenuOpen]);

  const allRangeOptions = useMemo(() => {
    const byKey = new Map<number, RangePreset & { isCustom: boolean }>();
    for (const opt of RANGE_OPTIONS) {
      byKey.set(Math.round(opt.days * 1440), { ...opt, isCustom: false });
    }
    for (const opt of customPresets) {
      const k = Math.round(opt.days * 1440);
      if (!byKey.has(k)) {
        byKey.set(k, { ...opt, isCustom: true });
      }
    }
    return Array.from(byKey.values()).sort((a, b) => a.days - b.days);
  }, [customPresets]);

  const addAndSelectPreset = (preset: RangePreset) => {
    const key = Math.round(preset.days * 1440);
    const existsInDefaults = RANGE_OPTIONS.some((o) => Math.round(o.days * 1440) === key);
    if (!existsInDefaults) {
      setCustomPresets((prev) => {
        if (prev.some((p) => Math.round(p.days * 1440) === key)) return prev;
        return [...prev, preset];
      });
    }
    setCustomRangeOpen(false);
    setCustomEndLive(false);
    onCustomRangeChange?.(null);
    onRangeDaysChange?.(preset.days);
    setPresetMenuOpen(false);
  };

  const removeCustomPreset = (days: number) => {
    const key = Math.round(days * 1440);
    setCustomPresets((prev) => prev.filter((p) => Math.round(p.days * 1440) !== key));
  };

  const handleShiftWindow = (direction: -1 | 1) => {
    if (!onCustomRangeChange) return;
    const nowMs = Date.now();
    const baseEndMs = customRange?.end.getTime() ?? nowMs;
    const baseStartMs = customRange?.start.getTime() ?? baseEndMs - rangeDays * 86400_000;
    const windowWidthMs = Math.max(60_000, baseEndMs - baseStartMs);
    const stepMs = windowStep.ms ?? windowWidthMs;

    let nextStartMs = baseStartMs + direction * stepMs;
    let nextEndMs = baseEndMs + direction * stepMs;

    if (direction > 0 && nextEndMs >= nowMs) {
      nextEndMs = nowMs;
      nextStartMs = nowMs - windowWidthMs;
    }

    onCustomRangeChange({ start: new Date(nextStartMs), end: new Date(nextEndMs) });
  };

  const canShiftForward = Boolean(
    customRange && customRange.end.getTime() < Date.now() - 30_000,
  );

  useEffect(() => {
    if (!customRange) return;
    setCustomRangeOpen(true);
    setCustomEndLive(false);
    setCustomFrom(toDatetimeLocalInput(customRange.start));
    setCustomTo(toDatetimeLocalInput(customRange.end));
  }, [customRange]);

  const applyCustomRange = (fromStr = customFrom, toStr = customTo, live = customEndLive) => {
    const start = new Date(fromStr);
    const end = live ? new Date() : new Date(toStr);
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || start.getTime() >= end.getTime()) {
      return;
    }
    onCustomRangeChange?.({ start, end });
  };

  useEffect(() => {
    if (!customRangeOpen || !customEndLive) return;
    const tick = () => {
      const now = new Date();
      const nextTo = toDatetimeLocalInput(now);
      setCustomTo(nextTo);
      applyCustomRange(customFrom, nextTo, true);
    };
    const id = window.setInterval(tick, 60_000);
    return () => window.clearInterval(id);
  }, [customRangeOpen, customEndLive, customFrom]);

  // Case Data
  const [caseModalOpen, setCaseModalOpen] = useState<boolean>(false);
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [qrRevealed, setQrRevealed] = useState<boolean>(false);
  const [qrExpanded, setQrExpanded] = useState<boolean>(false);
  const [copiedToken, setCopiedToken] = useState<boolean>(false);
  const [editingNotes, setEditingNotes] = useState<boolean>(false);
  const [notesDraft, setNotesDraft] = useState<string>('');

  const meta: PatientSidebarMeta = patientMeta ?? {
    patientId: data.patientId,
    firstName: 'Demo',
    lastName: 'Participant',
    birthDate: '01 Jan 1990',
    caseId: data.patientId,
    caseToken: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.demo-case-token',
    status: 'active',
  };

  const patientAge = useMemo(() => computeAgeYears(meta.birthDate), [meta.birthDate]);

  useEffect(() => {
    setQrRevealed(false);
    setQrExpanded(false);
    if (!caseModalOpen) return;
    let cancelled = false;
    void QRCode.toDataURL(meta.caseToken, { width: 560, margin: 1 }).then((url) => {
      if (!cancelled) setQrDataUrl(url);
    });
    return () => {
      cancelled = true;
    };
  }, [caseModalOpen, meta.caseToken]);

  const sourceMap = useMemo(() => {
    const map = new Map<string, SourceInfo>();
    for (const s of data.sources) map.set(s.id, s);
    return map;
  }, [data.sources]);

  const effectiveSourceIds = useMemo(
    () => selectedSourceIds.filter((id) => sourceMap.has(id)),
    [selectedSourceIds, sourceMap],
  );
  const isSourceFiltered =
    effectiveSourceIds.length > 0 && effectiveSourceIds.length < data.sources.length;
  const effectiveSourceSet = useMemo(
    () => new Set(effectiveSourceIds),
    [effectiveSourceIds],
  );

  const customWindowMs = useMemo<[number, number] | null>(() => {
    if (!customRange) return null;
    const fromMs = customRange.start.getTime();
    const toMs = customRange.end.getTime();
    if (Number.isNaN(fromMs) || Number.isNaN(toMs) || fromMs >= toMs) return null;
    return [fromMs, toMs];
  }, [customRange]);

  const activeTimeWindow = useMemo<[number, number]>(() => {
    if (customWindowMs) return customWindowMs;
    const endMs = data.generatedAt ? new Date(data.generatedAt).getTime() : Date.now();
    return [endMs - rangeDays * 86400_000, endMs];
  }, [customWindowMs, data.generatedAt, rangeDays]);

  const resolvedGrafanaUrl = useMemo(() => {
    if (!grafanaUrl) return null;
    try {
      const url = new URL(grafanaUrl, window.location.origin);
      const toMs = customWindowMs ? customWindowMs[1] : Date.now();
      const fromMs = customWindowMs ? customWindowMs[0] : toMs - rangeDays * 86400_000;
      url.searchParams.set('from', String(fromMs));
      url.searchParams.set('to', customRangeOpen && customEndLive ? 'now' : String(toMs));
      if (isDark) {
        url.searchParams.set('theme', 'dark');
      } else {
        url.searchParams.delete('theme');
      }
      return url.toString();
    } catch {
      return grafanaUrl;
    }
  }, [grafanaUrl, customWindowMs, rangeDays, customRangeOpen, customEndLive, isDark]);

  const filteredSeries = useMemo(() => {
    return data.series
      .filter((s) => !isSourceFiltered || effectiveSourceSet.has(s.sourceId))
      .map((s) => {
        if (!customWindowMs) return s;
        const [fromMs, toMs] = customWindowMs;
        return {
          ...s,
          points: s.points.filter((pt) => {
            const t = new Date(pt.ts).getTime();
            return t >= fromMs && t <= toMs;
          }),
        };
      })
      .filter((s) => s.points.length > 0);
  }, [data.series, isSourceFiltered, effectiveSourceSet, customWindowMs]);

  const workoutOverlayRanges = useMemo<WorkoutMarkerRange[]>(() => {
    const raw: WorkoutMarkerRange[] = [];
    for (const s of filteredSeries) {
      if (s.metric !== 'WORKOUT') continue;
      for (const pt of s.points) {
        const dur =
          typeof pt.durationMinutes === 'number' && pt.durationMinutes > 0
            ? pt.durationMinutes
            : pt.value > 0
              ? pt.value
              : 0;
        if (dur <= 0) continue;
        const startMs = new Date(pt.ts).getTime();
        if (!Number.isFinite(startMs)) continue;
        if (s.sourceId === 'garmin' && !pt.activityType && startMs % 86_400_000 === 0) continue;
        const cleaned = (pt.activityType ?? '')
          .trim()
          .replace(/^WORKOUT_ACTIVITY_TYPE_/i, '')
          .replace(/^ACTIVITY_TYPE_/i, '')
          .replace(/^EXERCISE_TYPE_/i, '');
        const label =
          !cleaned || cleaned.toUpperCase() === 'OTHER' || cleaned.toUpperCase() === 'WORKOUT'
            ? 'Workout'
            : cleaned
              .toLowerCase()
              .split(/[_\s-]+/)
              .filter(Boolean)
              .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
              .join(' ');
        const srcLabel = sourceMap.get(s.sourceId)?.label ?? s.sourceId;
        raw.push({
          startMs,
          endMs: startMs + dur * 60_000,
          label,
          sources: [srcLabel],
          preferredSourceId: s.sourceId,
        });
      }
    }
    if (raw.length === 0) return [];
    raw.sort((a, b) => a.startMs - b.startMs);
    const merged: WorkoutMarkerRange[] = [{ ...raw[0], sources: [...raw[0].sources] }];
    for (let i = 1; i < raw.length; i += 1) {
      const cur = raw[i];
      const last = merged[merged.length - 1];
      const overlapMs = Math.min(last.endMs, cur.endMs) - Math.max(last.startMs, cur.startMs);
      const minDurMs = Math.max(1, Math.min(last.endMs - last.startMs, cur.endMs - cur.startMs));
      // Only merge into a single marker when two providers recorded the same workout (>= 50% overlap of the shorter session); keep back-to-back workouts separate
      if (overlapMs >= minDurMs * 0.5) {
        last.endMs = Math.max(last.endMs, cur.endMs);
        if (last.label === 'Workout' && cur.label !== 'Workout') {
          last.label = cur.label;
          last.preferredSourceId = cur.preferredSourceId;
        }
        for (const srcName of cur.sources) {
          if (!last.sources.includes(srcName)) {
            last.sources.push(srcName);
          }
        }
      } else {
        merged.push({ ...cur, sources: [...cur.sources] });
      }
    }
    return merged;
  }, [filteredSeries, sourceMap]);

  const metricGroups = useMemo<MetricGroup[]>(() => {
    const byMetric = new Map<string, MetricSeries[]>();
    for (const s of filteredSeries) {
      const key = s.metric.trim().toUpperCase();
      const list = byMetric.get(key) ?? [];
      list.push(s);
      byMetric.set(key, list);
    }
    const groups: MetricGroup[] = [];
    for (const [metric, list] of byMetric.entries()) {
      const first = list[0];
      groups.push({
        config: getMetricConfig(metric, first.label, first.unit, patientAge),
        series: list,
      });
    }
    return groups.sort((a, b) => a.config.order - b.config.order);
  }, [filteredSeries, patientAge]);

  const availableCategories = useMemo<MetricCategory[]>(() => {
    const present = new Set(metricGroups.map((g) => g.config.category));
    return CATEGORY_ORDER.filter((cat) => present.has(cat));
  }, [metricGroups]);

  const effectiveTab: ActiveTab =
    activeTab === 'overview' ||
      activeTab === 'table' ||
      availableCategories.includes(activeTab)
      ? activeTab
      : 'overview';

  const overviewGroups = useMemo(() => {
    const nonHypno = metricGroups.filter((g) => g.config.chartKind !== 'hypnogram');
    const picked: MetricGroup[] = [];
    const usedCategories = new Set<MetricCategory>();
    for (const g of nonHypno) {
      if (picked.length >= 2) break;
      if (!usedCategories.has(g.config.category)) {
        picked.push(g);
        usedCategories.add(g.config.category);
      }
    }
    if (picked.length < 2) {
      for (const g of nonHypno) {
        if (picked.length >= 2) break;
        if (!picked.includes(g)) picked.push(g);
      }
    }
    return picked;
  }, [metricGroups]);

  const tabGroups = useMemo(() => {
    if (effectiveTab === 'overview') return overviewGroups;
    if (effectiveTab === 'table') return metricGroups;
    return metricGroups.filter((g) => g.config.category === effectiveTab);
  }, [effectiveTab, metricGroups, overviewGroups]);

  const kpiGroups = useMemo(
    () => metricGroups.filter((g) => g.config.showKpi).slice(0, 5),
    [metricGroups],
  );

  const hasMultipleSources = data.sources.length > 1;
  const hasOverlappingMetrics = useMemo(
    () => metricGroups.some((g) => g.series.length > 1),
    [metricGroups],
  );

  const sleepStageSourceEntries = useMemo<SleepStageSourceEntry[]>(() => {
    const sleepStageGroup = metricGroups.find((g) => g.config.metric === 'SLEEP_STAGE');
    if (!sleepStageGroup || sleepStageGroup.series.length === 0) return [];
    const best = pickBestSleepSeries(sleepStageGroup.series);
    const ordered = [best, ...sleepStageGroup.series.filter((s) => s !== best)];
    return ordered
      .map((s) => {
        const src = sourceMap.get(s.sourceId);
        return {
          sourceId: s.sourceId,
          label: src?.label ?? s.sourceId,
          color: getSourceColor(s.sourceId, src?.color),
          nights: extractSleepNightSummaries(s),
        };
      })
      .filter((entry) => entry.nights.length > 0);
  }, [metricGroups, sourceMap]);

  const activeSleepStageEntry =
    sleepStageSourceEntries.find((e) => e.sourceId === selectedSleepStageSourceId) ??
    sleepStageSourceEntries[0] ??
    null;

  const renderChartCard = (group: MetricGroup) => {
    const isHypnogram = group.config.chartKind === 'hypnogram';
    const isWorkoutTimeline = group.config.chartKind === 'workout_timeline';
    const isWide = isHypnogram || isWorkoutTimeline;
    const bestSleepSeries = isHypnogram ? pickBestSleepSeries(group.series) : null;
    const sleepSessions = bestSleepSeries ? splitSleepSessions(bestSleepSeries) : [];
    const activeSleepIdx =
      sleepSessions.length > 0
        ? Math.min(
          sleepSessions.length - 1,
          Math.max(0, selectedSleepNightIdx ?? sleepSessions.length - 1),
        )
        : 0;
    const activeSleepSeries = sleepSessions[activeSleepIdx] ?? bestSleepSeries;
    const effectiveGroup: MetricGroup =
      isHypnogram && activeSleepSeries ? { ...group, series: [activeSleepSeries] } : group;

    const hasSleepDurationModes =
      group.config.metric === 'SLEEP_DURATION' && activeSleepStageEntry !== null;
    const isSingleNightSleepStages =
      hasSleepDurationModes &&
      sleepDurationView === 'stages' &&
      activeSleepStageEntry !== null &&
      activeSleepStageEntry.nights.length === 1;
    const singleNightSummary = isSingleNightSleepStages
      ? activeSleepStageEntry.nights[0]
      : null;
    const scheduleEntries = compareSources
      ? sleepStageSourceEntries
      : activeSleepStageEntry
        ? [activeSleepStageEntry]
        : [];
    const scheduleUniqueNightCount = new Set(
      scheduleEntries.flatMap((e) => e.nights.map((n) => n.label)),
    ).size;
    const isSingleNightSleepSchedule =
      hasSleepDurationModes &&
      sleepDurationView === 'schedule' &&
      scheduleUniqueNightCount === 1;
    const isCategorySleepDuration = hasSleepDurationModes && sleepDurationView !== 'total';
    const isCumulativeBarMetric =
      group.config.kpiMode === 'daily_sum' && group.config.chartKind === 'bar';

    const totalPointsInGroup = group.series.reduce((sum, s) => sum + s.points.length, 0);
    const isSingleReadingGroup =
      !isHypnogram &&
      !isWorkoutTimeline &&
      !isCategorySleepDuration &&
      totalPointsInGroup >= 1 &&
      group.series.every((s) => s.points.length <= 1);

    const windowSpanHours = (activeTimeWindow[1] - activeTimeWindow[0]) / 3_600_000;
    const requestedCumulativeMode: 'daily' | 'hourly' =
      cumulativeViewMode === 'auto'
        ? windowSpanHours <= 36
          ? 'hourly'
          : 'daily'
        : cumulativeViewMode;
    const cumulativeResult =
      isCumulativeBarMetric && !isSingleReadingGroup
        ? buildCumulativeBarOption(
          effectiveGroup,
          sourceMap,
          compareSources,
          isDark,
          requestedCumulativeMode,
        )
        : null;

    const nightlySleepResult =
      group.config.metric === 'SLEEP_DURATION' &&
        !hasSleepDurationModes &&
        !isSingleReadingGroup
        ? buildSleepNightlyBarOption(effectiveGroup, sourceMap, compareSources, isDark)
        : null;
    const isNightlySleepBarActive =
      nightlySleepResult !== null &&
      (!nightlySleepResult.hasRawSegments || sleepSegmentView === 'nightly');

    const option =
      isSingleNightSleepStages && singleNightSummary
        ? buildSleepSingleNightDonutOption(singleNightSummary, isDark)
        : hasSleepDurationModes && sleepDurationView === 'stages' && activeSleepStageEntry
          ? buildSleepStagesStackedOption(
            activeSleepStageEntry.nights,
            isDark,
            group.config.referenceBand,
          )
          : hasSleepDurationModes && sleepDurationView === 'schedule'
            ? buildSleepScheduleOption(scheduleEntries, isDark)
            : isNightlySleepBarActive && nightlySleepResult
              ? nightlySleepResult.option
              : cumulativeResult
                ? cumulativeResult.option
                : buildChartOption(
                  effectiveGroup,
                  sourceMap,
                  compareSources,
                  isDark,
                  activeTimeWindow,
                  showWorkoutMarkers ? workoutOverlayRanges : undefined,
                );
    const singleSource =
      group.series.length === 1
        ? sourceMap.get(group.series[0].sourceId)?.label ?? group.series[0].sourceId
        : null;
    const sleepSummary = activeSleepSeries ? computeSleepBlocks(activeSleepSeries) : null;
    const sleepNightLabel = (() => {
      if (!sleepSummary || sleepSummary.blocks.length === 0) return null;
      const startDt = new Date(sleepSummary.blocks[0].startMs);
      const endDt = new Date(sleepSummary.blocks[sleepSummary.blocks.length - 1].endMs);
      const fmtDate = (d: Date) =>
        d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
      const fmtTime = (d: Date) =>
        d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', hour12: false });
      const sameDay =
        startDt.getFullYear() === endDt.getFullYear() &&
        startDt.getMonth() === endDt.getMonth() &&
        startDt.getDate() === endDt.getDate();
      const rangeStr = sameDay
        ? `${fmtDate(startDt)} ${fmtTime(startDt)}-${fmtTime(endDt)}`
        : `${fmtDate(startDt)} ${fmtTime(startDt)} - ${fmtDate(endDt)} ${fmtTime(endDt)}`;
      const srcLabel = activeSleepSeries
        ? sourceMap.get(activeSleepSeries.sourceId)?.label ?? activeSleepSeries.sourceId
        : null;
      return srcLabel ? `${rangeStr} · ${srcLabel}` : rangeStr;
    })();
    const cardTitle =
      isHypnogram && sleepSessions.length > 1 ? 'Sleep Stages' : group.config.label;

    return (
      <div
        key={group.config.metric}
        className={`surface-card p-4 ${isWide ? 'xl:col-span-2' : ''}`}
      >
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">{cardTitle}</h3>
            {hasSleepDurationModes ? (
              <>
                <div className="inline-flex items-center rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                  {(
                    [
                      { id: 'stages', label: 'Stages' },
                      { id: 'schedule', label: 'Schedule' },
                      { id: 'total', label: 'Total' },
                    ] as const
                  ).map((mode) => (
                    <button
                      key={mode.id}
                      type="button"
                      onClick={() => setSleepDurationView(mode.id)}
                      className={`rounded px-2 py-0.5 font-medium transition-colors ${sleepDurationView === mode.id
                        ? 'bg-primary text-primary-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      {mode.label}
                    </button>
                  ))}
                </div>
                {sleepStageSourceEntries.length > 1 &&
                  (sleepDurationView === 'stages' ||
                    (sleepDurationView === 'schedule' && !compareSources)) ? (
                  <div className="inline-flex items-center gap-0.5 rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                    {sleepStageSourceEntries.map((entry) => {
                      const active = activeSleepStageEntry?.sourceId === entry.sourceId;
                      return (
                        <button
                          key={entry.sourceId}
                          type="button"
                          onClick={() => setSelectedSleepStageSourceId(entry.sourceId)}
                          className={`inline-flex items-center gap-1 rounded px-2 py-0.5 font-medium transition-colors ${active
                            ? 'bg-muted text-foreground'
                            : 'text-muted-foreground hover:text-foreground'
                            }`}
                        >
                          <span
                            className="h-2 w-2 rounded-full"
                            style={{ backgroundColor: entry.color }}
                          />
                          {entry.label}
                        </button>
                      );
                    })}
                  </div>
                ) : null}
              </>
            ) : null}
            {nightlySleepResult && nightlySleepResult.hasRawSegments ? (
              <div className="inline-flex items-center rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                {(
                  [
                    { id: 'nightly', label: 'Nightly' },
                    { id: 'segments', label: 'Segments' },
                  ] as const
                ).map((mode) => (
                  <button
                    key={mode.id}
                    type="button"
                    onClick={() => setSleepSegmentView(mode.id)}
                    className={`rounded px-2 py-0.5 font-medium transition-colors ${sleepSegmentView === mode.id
                      ? 'bg-primary text-primary-foreground'
                      : 'text-muted-foreground hover:text-foreground'
                      }`}
                  >
                    {mode.label}
                  </button>
                ))}
              </div>
            ) : null}
            {cumulativeResult && cumulativeResult.hasAnyIntraday ? (
              <>
                <div className="inline-flex items-center rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                  {(
                    [
                      { id: 'daily', label: 'Daily' },
                      { id: 'hourly', label: 'Hourly' },
                    ] as const
                  ).map((mode) => (
                    <button
                      key={mode.id}
                      type="button"
                      onClick={() => setCumulativeViewMode(mode.id)}
                      className={`rounded px-2 py-0.5 font-medium transition-colors ${cumulativeResult.effectiveMode === mode.id
                        ? 'bg-primary text-primary-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      {mode.label}
                    </button>
                  ))}
                </div>
                {cumulativeResult.dailyOnlyBadges.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                    {cumulativeResult.dailyOnlyBadges.map((badge) => (
                      <span
                        key={badge.sourceId}
                        title="Daily total only (provider does not expose hourly values)"
                        className="inline-flex items-center gap-1 rounded-md border border-border bg-muted/30 px-2 py-0.5"
                      >
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: badge.color }}
                        />
                        <span className="font-medium text-foreground">{badge.label}:</span>
                        <span className="tabular-nums">
                          {formatNum(badge.total, group.config.decimals ?? 0)}/d
                        </span>
                      </span>
                    ))}
                  </div>
                ) : null}
              </>
            ) : null}
            {isWide && sleepSessions.length > 1 ? (
              <div className="inline-flex items-center gap-1 rounded-md border border-border bg-muted/30 px-1 py-0.5 text-[11px] text-muted-foreground">
                <button
                  type="button"
                  disabled={activeSleepIdx <= 0}
                  onClick={() => setSelectedSleepNightIdx(Math.max(0, activeSleepIdx - 1))}
                  title="Previous night"
                  className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                >
                  <ChevronLeft className="h-3 w-3" />
                </button>
                <span className="px-1 font-medium text-foreground">
                  {sleepNightLabel}
                </span>
                <span className="text-[10px] opacity-70">
                  ({activeSleepIdx + 1}/{sleepSessions.length})
                </span>
                <button
                  type="button"
                  disabled={activeSleepIdx >= sleepSessions.length - 1}
                  onClick={() =>
                    setSelectedSleepNightIdx(
                      Math.min(sleepSessions.length - 1, activeSleepIdx + 1),
                    )
                  }
                  title="Next night"
                  className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                >
                  <ChevronRight className="h-3 w-3" />
                </button>
              </div>
            ) : sleepNightLabel ? (
              <span className="text-xs font-normal text-muted-foreground">
                {sleepNightLabel}
              </span>
            ) : null}
          </div>
          {sleepSummary ? (
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground">
              {(['deep', 'light', 'rem', 'awake'] as SleepStage[]).map((st) => (
                <span key={st} className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2.5 w-2.5 rounded-sm"
                    style={{ backgroundColor: SLEEP_STAGE_META[st].color }}
                  />
                  <span className="font-medium text-foreground">{SLEEP_STAGE_META[st].label}</span>
                  <span>{formatMinutes(sleepSummary.totals[st])}</span>
                </span>
              ))}
            </div>
          ) : (
            <span className="text-[11px] text-muted-foreground">
              {group.config.unit || CATEGORY_LABELS[group.config.category]}
              {group.config.referenceBand
                ? ` · Ref ${group.config.referenceBand[0]}-${group.config.referenceBand[1]}${group.config.ageAdjustedReference && patientAge !== null
                  ? ` (age ${patientAge})`
                  : ''
                }`
                : ''}
              {singleSource ? ` · ${singleSource}` : ''}
            </span>
          )}
        </div>
        {isSingleNightSleepStages && singleNightSummary ? (
          <div className="grid grid-cols-1 items-center gap-4 sm:grid-cols-[190px_1fr]">
            <EChartBox option={option} height={210} isDark={isDark} showZoomControls={false} />
            <div className="space-y-2.5 text-xs">
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border/60 pb-2">
                <div>
                  <div className="font-semibold text-foreground">{singleNightSummary.label}</div>
                  <div className="text-[11px] text-muted-foreground">
                    {new Date(singleNightSummary.startMs).toLocaleTimeString('en-GB', {
                      hour: '2-digit',
                      minute: '2-digit',
                      hour12: false,
                    })}{' '}
                    -{' '}
                    {new Date(singleNightSummary.endMs).toLocaleTimeString('en-GB', {
                      hour: '2-digit',
                      minute: '2-digit',
                      hour12: false,
                    })}
                  </div>
                </div>
                <div className="text-right">
                  <div className="font-semibold text-foreground">
                    {singleNightSummary.totalBedMins > 0
                      ? `${Math.round((singleNightSummary.asleepMins / singleNightSummary.totalBedMins) * 100)}% efficiency`
                      : ''}
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    In bed: {formatMinutes(singleNightSummary.totalBedMins)}
                  </div>
                </div>
              </div>
              <div className="space-y-1.5">
                {(['deep', 'light', 'rem', 'awake'] as SleepStage[]).map((st) => {
                  const mins = singleNightSummary.totals[st];
                  const pct =
                    singleNightSummary.totalBedMins > 0
                      ? Math.round((mins / singleNightSummary.totalBedMins) * 100)
                      : 0;
                  return (
                    <div key={st} className="flex items-center justify-between gap-3">
                      <span className="inline-flex items-center gap-2 text-muted-foreground">
                        <span
                          className="h-2.5 w-2.5 rounded-sm"
                          style={{ backgroundColor: SLEEP_STAGE_META[st].color }}
                        />
                        <span className="font-medium text-foreground">
                          {SLEEP_STAGE_META[st].label}
                        </span>
                      </span>
                      <span className="tabular-nums text-foreground">
                        <strong>{formatMinutes(mins)}</strong>{' '}
                        <span className="text-muted-foreground">({pct}%)</span>
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        ) : isWorkoutTimeline ? (
          <WorkoutTimelineCard
            workoutSeries={effectiveGroup.series}
            allSeries={data.series}
            sourceMap={sourceMap}
            isDark={isDark}
            onInspectRange={onZoomRangeChange}
            focusedWorkout={focusedWorkout}
          />
        ) : isSingleNightSleepSchedule ? (
          renderSingleNightScheduleView(scheduleEntries)
        ) : isSingleReadingGroup ? (
          renderSingleReadingView(effectiveGroup, sourceMap)
        ) : (
          <EChartBox
            option={option}
            height={isWide ? 220 : 250}
            group={
              group.config.chartKind === 'hypnogram' ||
                isCategorySleepDuration ||
                isNightlySleepBarActive ||
                cumulativeResult !== null
                ? undefined
                : 'patient-dashboard'
            }
            isDark={isDark}
            showZoomControls={showZoomControls}
            onZoomRangeChange={
              group.config.chartKind === 'hypnogram' ||
                isCategorySleepDuration ||
                isNightlySleepBarActive ||
                cumulativeResult !== null
                ? undefined
                : onZoomRangeChange
            }
            onSeriesClick={
              group.config.chartKind === 'line'
                ? (params) => {
                  if (params.seriesName === '__workout_markers__' && Array.isArray(params.value)) {
                    const startMs = Number(params.value[0]);
                    const markerIdx = Number(params.value[2]);
                    const marker = Number.isFinite(markerIdx)
                      ? workoutOverlayRanges[markerIdx]
                      : undefined;
                    if (Number.isFinite(startMs)) {
                      setFocusedWorkout((prev) => ({
                        startMs,
                        sourceId: marker?.preferredSourceId,
                        label: marker?.label,
                        nonce: (prev?.nonce ?? 0) + 1,
                      }));
                      setActiveTab('activity');
                    }
                  }
                }
                : undefined
            }
          />
        )}
      </div>
    );
  };

  const renderSummaryTable = (groups: MetricGroup[], compact = false) => {
    const rows = groups.filter((g) => g.config.chartKind !== 'hypnogram');
    if (rows.length === 0) return null;
    const rangeLabel = customRangeOpen ? 'Custom' : `${rangeDays}d`;
    return (
      <div className="surface-card overflow-hidden p-4">
        <div className="mb-2.5 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-foreground">
            {compact ? `Summary (${rangeLabel})` : `All Metrics - Clinical Summary (${rangeLabel})`}
          </h3>
          {compact ? (
            <button
              type="button"
              onClick={() => setActiveTab('table')}
              className="text-xs font-medium text-primary hover:underline print:hidden"
            >
              Full table →
            </button>
          ) : null}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-border text-muted-foreground">
                <th className="py-2 pr-4 font-medium">Metric</th>
                <th className="py-2 pr-4 font-medium">Avg/Latest</th>
                <th className="py-2 pr-4 font-medium">Min-Max</th>
                <th className="py-2 pr-4 font-medium">14d Baseline</th>
                <th className="py-2 pr-4 font-medium">Source</th>
                {!compact ? <th className="py-2 text-right font-medium">Samples</th> : null}
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {rows.map((group) => {
                const summary = summarizeGroup(group);
                if (!summary) return null;
                const dec = group.config.decimals ?? 0;
                const unit = group.config.unit ? ` ${group.config.unit}` : '';
                const valueText =
                  group.config.chartKind === 'blood_pressure' &&
                    summary.secondaryLatest !== undefined
                    ? `${formatNum(summary.primaryValue, 0)}/${formatNum(summary.secondaryLatest, 0)}`
                    : formatNum(summary.primaryValue, dec);
                return (
                  <tr key={group.config.metric} className="text-foreground">
                    <td className="py-2 pr-4 font-medium">
                      <button
                        type="button"
                        onClick={() => setActiveTab(group.config.category)}
                        className="text-left hover:text-primary hover:underline"
                      >
                        {group.config.label}
                      </button>
                    </td>
                    <td className="py-2 pr-4 font-semibold">
                      {valueText}
                      {unit}
                    </td>
                    <td className="py-2 pr-4 text-muted-foreground">
                      {formatNum(summary.min, dec)}-{formatNum(summary.max, dec)}
                      {unit}
                    </td>
                    <td className="py-2 pr-4 text-muted-foreground">
                      {summary.baseline !== undefined
                        ? `${formatNum(summary.baseline, dec)}${unit}`
                        : '-'}
                    </td>
                    <td className="py-2 pr-4 text-muted-foreground">
                      {group.series
                        .map((s) => sourceMap.get(s.sourceId)?.label ?? s.sourceId)
                        .join(', ')}
                    </td>
                    {!compact ? (
                      <td className="py-2 text-right text-muted-foreground">{summary.count}</td>
                    ) : null}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    );
  };

  return (
    <>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[260px_minmax(0,1fr)] lg:items-start">
        {/* Left Sidebar: Patient Info + Connected Sources + Optional Dev Switcher */}
        <aside className="space-y-4 lg:sticky lg:top-24">
          <div className="surface-card p-4 space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-primary/15 text-primary">
                  <UserRound className="h-4 w-4" />
                </div>
                <div className="min-w-0">
                  <h2 className="truncate text-sm font-semibold text-foreground">
                    {meta.firstName} {meta.lastName}
                  </h2>
                  <p className="truncate text-xs text-muted-foreground">
                    {meta.birthDate}
                    {patientAge !== null ? ` (${patientAge} yrs)` : ''}
                  </p>
                </div>
              </div>
              <span className="shrink-0 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium capitalize text-emerald-600 dark:text-emerald-400">
                {meta.status}
              </span>
            </div>

            <dl className="space-y-1.5 border-t border-border/60 pt-3 text-xs">
              {meta.studyArm ? (
                <div className="flex justify-between gap-2">
                  <dt className="text-muted-foreground">Study</dt>
                  <dd className="font-medium text-foreground">{meta.studyArm}</dd>
                </div>
              ) : null}
              {meta.enrolledSince ? (
                <div className="flex justify-between gap-2">
                  <dt className="text-muted-foreground">Enrolled</dt>
                  <dd className="font-medium text-foreground">{meta.enrolledSince}</dd>
                </div>
              ) : null}
              <div className="flex justify-between gap-2">
                <dt className="text-muted-foreground">Metrics</dt>
                <dd className="font-medium text-foreground">{metricGroups.length} active</dd>
              </div>
            </dl>

            {meta.notes || onSaveNotes ? (
              <div className="border-t border-border/60 pt-2.5 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[10px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Notes
                  </span>
                  {onSaveNotes && !editingNotes ? (
                    <button
                      type="button"
                      onClick={() => {
                        setNotesDraft(meta.notes ?? '');
                        setEditingNotes(true);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground print:hidden"
                      title="Edit notes"
                    >
                      <Pencil className="h-3 w-3" />
                      {meta.notes ? 'Edit' : 'Add'}
                    </button>
                  ) : null}
                </div>
                {editingNotes ? (
                  <div className="space-y-1.5 print:hidden">
                    <textarea
                      rows={3}
                      value={notesDraft}
                      onChange={(e) => setNotesDraft(e.target.value)}
                      placeholder="Add clinical note..."
                      className="w-full resize-none rounded-md border border-border bg-background px-2 py-1.5 text-xs text-foreground outline-none focus:ring-1 focus:ring-primary/50"
                    />
                    <div className="flex justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setEditingNotes(false)}
                        className="rounded-md px-2 py-1 text-[11px] text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          onSaveNotes?.(notesDraft.trim());
                          setEditingNotes(false);
                        }}
                        className="rounded-md bg-primary px-2.5 py-1 text-[11px] font-medium text-primary-foreground hover:opacity-90"
                      >
                        Save
                      </button>
                    </div>
                  </div>
                ) : meta.notes ? (
                  <p className="text-xs text-muted-foreground leading-relaxed whitespace-pre-wrap">
                    {meta.notes}
                  </p>
                ) : (
                  <p className="text-xs italic text-muted-foreground/70">No notes yet</p>
                )}
              </div>
            ) : null}

            <div className="space-y-1.5 print:hidden">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="w-full h-8 text-xs"
                onClick={() => setCaseModalOpen(true)}
              >
                <QrCode className="mr-1.5 h-3.5 w-3.5" />
                Case Data & QR
              </Button>
              {resolvedGrafanaUrl ? (
                <a
                  href={resolvedGrafanaUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-8 w-full items-center justify-center rounded-md border border-border bg-transparent px-3 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
                >
                  <ExternalLink className="mr-1.5 h-3.5 w-3.5" />
                  Open in Grafana
                </a>
              ) : null}
            </div>
          </div>

          <div className="surface-card p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                Data Sources
              </span>
              {hasMultipleSources && isSourceFiltered ? (
                <button
                  type="button"
                  onClick={() => setSelectedSourceIds([])}
                  className="text-[11px] font-medium text-primary hover:underline"
                >
                  Show all
                </button>
              ) : null}
            </div>

            <div className="space-y-1">
              {data.sources.map((src) => {
                const color = getSourceColor(src.id, src.color);
                const isSelected = isSourceFiltered && effectiveSourceSet.has(src.id);
                const isDimmed = isSourceFiltered && !isSelected;
                return (
                  <button
                    key={src.id}
                    type="button"
                    disabled={!hasMultipleSources}
                    onClick={() =>
                      setSelectedSourceIds((prev) => {
                        const valid = prev.filter((id) => sourceMap.has(id));
                        const next = valid.includes(src.id)
                          ? valid.filter((id) => id !== src.id)
                          : [...valid, src.id];
                        return next.length === 0 || next.length >= data.sources.length ? [] : next;
                      })
                    }
                    className={`w-full rounded-lg px-2.5 py-2 text-left transition-colors ${isSelected
                      ? 'bg-primary/12 ring-1 ring-primary/40'
                      : hasMultipleSources
                        ? 'hover:bg-muted/60'
                        : ''
                      } ${isDimmed ? 'opacity-50' : ''}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className="h-2.5 w-2.5 shrink-0 rounded-full"
                          style={{ backgroundColor: color }}
                        />
                        <span className="truncate text-xs font-medium text-foreground">
                          {src.label}
                        </span>
                      </div>
                      {isSelected ? (
                        <Check className="h-3.5 w-3.5 shrink-0 text-primary" />
                      ) : (
                        <span className="shrink-0 text-[11px] text-muted-foreground">
                          {formatRelativeSync(src.lastSyncedAt)}
                        </span>
                      )}
                    </div>
                    {src.authStatus === 'reauth_required' ? (
                      <div
                        title={
                          src.authError
                            ? `Patient needs to reconnect ${src.label} in the mobile app (${src.authError})`
                            : `Patient needs to reconnect ${src.label} in the mobile app`
                        }
                        className="mt-1 pl-4 flex items-center gap-1 text-[11px] font-medium text-amber-500"
                      >
                        <AlertTriangle className="h-3 w-3 shrink-0" />
                        <span>Reconnect needed</span>
                      </div>
                    ) : null}
                    {src.deviceHint ? (
                      <p
                        title={src.deviceHint.replace(/\n/g, ' · ')}
                        className="mt-0.5 pl-4 text-[11px] leading-snug text-muted-foreground whitespace-pre-line line-clamp-2"
                      >
                        {src.deviceHint}
                      </p>
                    ) : null}
                  </button>
                );
              })}
            </div>

            {hasMultipleSources &&
              hasOverlappingMetrics &&
              (!isSourceFiltered || effectiveSourceIds.length > 1) ? (
              <div className="border-t border-border/60 pt-2.5 print:hidden">
                <button
                  type="button"
                  onClick={() => setCompareSources((v) => !v)}
                  className="flex w-full items-center justify-between rounded-lg border border-border px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                >
                  <span className="flex items-center gap-1.5">
                    <Layers className="h-3.5 w-3.5" />
                    Overlap view
                  </span>
                  <span className="font-medium text-foreground">
                    {compareSources ? 'Compare' : 'Combined'}
                  </span>
                </button>
              </div>
            ) : null}
          </div>

          {sidebarFooter ? <div className="print:hidden">{sidebarFooter}</div> : null}
        </aside>

        {/* Main Content Area */}
        <div className="min-w-0 space-y-4">
          {/* In Page Tab Bar */}
          <div className="space-y-2 border-b border-border pb-2 print:hidden">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <nav className="flex flex-wrap items-center gap-1" aria-label="Dashboard sections">
                <button
                  type="button"
                  onClick={() => setActiveTab('overview')}
                  className={`px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${effectiveTab === 'overview'
                    ? 'text-foreground bg-muted/70'
                    : 'text-muted-foreground hover:text-foreground hover:bg-muted/40'
                    }`}
                >
                  Overview
                </button>
                {availableCategories.map((cat) => {
                  const count = metricGroups.filter((g) => g.config.category === cat).length;
                  const isActive = effectiveTab === cat;
                  return (
                    <button
                      key={cat}
                      type="button"
                      onClick={() => setActiveTab(cat)}
                      className={`px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${isActive
                        ? 'text-foreground bg-muted/70'
                        : 'text-muted-foreground hover:text-foreground hover:bg-muted/40'
                        }`}
                    >
                      {CATEGORY_LABELS[cat]}
                      <span className="ml-1.5 text-xs opacity-60">{count}</span>
                    </button>
                  );
                })}
                <button
                  type="button"
                  onClick={() => setActiveTab('table')}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${effectiveTab === 'table'
                    ? 'text-foreground bg-muted/70'
                    : 'text-muted-foreground hover:text-foreground hover:bg-muted/40'
                    }`}
                >
                  <Table2 className="h-3.5 w-3.5" />
                  Table
                </button>
              </nav>

              <div className="flex flex-wrap items-center gap-1.5">
                {onRangeDaysChange ? (
                  <div ref={presetMenuRef} className="relative inline-flex rounded-lg border border-border bg-muted/30 p-0.5">
                    {allRangeOptions.map((opt) => (
                      <button
                        key={opt.days}
                        type="button"
                        onClick={() => {
                          setCustomRangeOpen(false);
                          setPresetMenuOpen(false);
                          onCustomRangeChange?.(null);
                          onRangeDaysChange(opt.days);
                        }}
                        className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${!customRangeOpen && Math.abs(rangeDays - opt.days) < 1e-4
                          ? 'bg-primary text-primary-foreground'
                          : 'text-muted-foreground hover:text-foreground'
                          }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => setPresetMenuOpen((v) => !v)}
                      title="Add or manage custom range presets"
                      className={`inline-flex items-center justify-center rounded-md px-1.5 py-1 text-xs font-medium transition-colors ${presetMenuOpen
                        ? 'bg-muted text-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setPresetMenuOpen(false);
                        if (!customRangeOpen) {
                          const baseEnd = customRange?.end ?? (data.generatedAt ? new Date(data.generatedAt) : new Date());
                          const baseStart = customRange?.start ?? new Date(baseEnd.getTime() - rangeDays * 86400_000);
                          setCustomFrom(toDatetimeLocalInput(baseStart));
                          setCustomTo(toDatetimeLocalInput(baseEnd));
                          setCustomEndLive(false);
                          setCustomRangeOpen(true);
                        } else {
                          setCustomRangeOpen(false);
                          setCustomEndLive(false);
                          if (customRange) onCustomRangeChange?.(null);
                        }
                      }}
                      className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${customRangeOpen
                        ? 'bg-primary text-primary-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      <CalendarRange className="h-3 w-3" />
                      Custom
                    </button>

                    {presetMenuOpen ? (
                      <div className="absolute right-0 top-full z-30 mt-1.5 w-64 rounded-xl border border-border bg-card p-3 shadow-lg space-y-2.5">
                        <div className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                          Quick Presets
                        </div>
                        <div className="flex flex-wrap gap-1">
                          {QUICK_SUGGESTION_PRESETS.map((sug) => {
                            const exists = customPresets.some(
                              (p) => Math.round(p.days * 1440) === Math.round(sug.days * 1440),
                            );
                            return (
                              <button
                                key={sug.label}
                                type="button"
                                onClick={() => addAndSelectPreset(sug)}
                                className={`rounded-md border px-2 py-0.5 text-xs font-medium transition-colors ${exists
                                  ? 'border-primary/40 bg-primary/15 text-primary'
                                  : 'border-border bg-muted/30 text-muted-foreground hover:text-foreground'
                                  }`}
                              >
                                +{sug.label}
                              </button>
                            );
                          })}
                        </div>

                        <div className="border-t border-border/60 pt-2 space-y-1.5">
                          <div className="text-[11px] font-medium text-muted-foreground">
                            Custom duration
                          </div>
                          <div className="flex items-center gap-1.5">
                            <input
                              type="number"
                              min={1}
                              max={365}
                              value={newPresetAmount}
                              onChange={(e) => setNewPresetAmount(e.target.value)}
                              className="w-16 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground outline-none focus:ring-1 focus:ring-primary/50"
                            />
                            <select
                              value={newPresetUnit}
                              onChange={(e) => setNewPresetUnit(e.target.value as 'h' | 'd')}
                              className="rounded-md border border-border bg-background px-1.5 py-1 text-xs text-foreground outline-none"
                            >
                              <option value="h">hours</option>
                              <option value="d">days</option>
                            </select>
                            <button
                              type="button"
                              onClick={() => {
                                const n = Number(newPresetAmount);
                                if (!Number.isFinite(n) || n <= 0) return;
                                const days = newPresetUnit === 'h' ? n / 24 : n;
                                const label = `${Math.round(n)}${newPresetUnit}`;
                                addAndSelectPreset({ label, days });
                              }}
                              className="ml-auto rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground hover:opacity-90"
                            >
                              Add
                            </button>
                          </div>
                        </div>

                        {customPresets.length > 0 ? (
                          <div className="border-t border-border/60 pt-2 space-y-1">
                            <div className="text-[11px] font-medium text-muted-foreground">
                              Saved custom presets
                            </div>
                            <div className="flex flex-wrap gap-1">
                              {customPresets.map((p) => (
                                <span
                                  key={p.days}
                                  className="inline-flex items-center gap-1 rounded-md border border-border bg-muted/40 px-2 py-0.5 text-xs text-foreground"
                                >
                                  {p.label}
                                  <button
                                    type="button"
                                    onClick={() => removeCustomPreset(p.days)}
                                    title={`Remove ${p.label}`}
                                    className="text-muted-foreground hover:text-destructive"
                                  >
                                    <X className="h-3 w-3" />
                                  </button>
                                </span>
                              ))}
                            </div>
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                ) : null}
                {onCustomRangeChange ? (
                  <div
                    ref={stepMenuRef}
                    className="relative inline-flex items-center rounded-lg border border-border bg-muted/30 p-0.5"
                    title="Slide time window backward or forward"
                  >
                    <button
                      type="button"
                      onClick={() => handleShiftWindow(-1)}
                      title={`Shift window back by ${windowStep.ms === null ? '1 window' : windowStep.label}`}
                      className="inline-flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setPresetMenuOpen(false);
                        setStepMenuOpen((v) => !v);
                      }}
                      title="Configure slide step size"
                      className={`rounded-md px-1.5 py-0.5 text-[11px] font-medium transition-colors ${stepMenuOpen
                        ? 'bg-muted text-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      ±{windowStep.label}
                    </button>
                    <button
                      type="button"
                      disabled={!canShiftForward}
                      onClick={() => handleShiftWindow(1)}
                      title={`Shift window forward by ${windowStep.ms === null ? '1 window' : windowStep.label}`}
                      className="inline-flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>

                    {stepMenuOpen ? (
                      <div className="absolute right-0 top-full z-30 mt-1.5 w-60 rounded-xl border border-border bg-card p-3 shadow-lg space-y-2.5">
                        <div className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                          Slide Step
                        </div>
                        <div className="flex flex-wrap gap-1">
                          {WINDOW_STEP_PRESETS.map((opt) => {
                            const active =
                              windowStep.ms === opt.ms && windowStep.label === opt.label;
                            return (
                              <button
                                key={opt.label}
                                type="button"
                                onClick={() => {
                                  setWindowStep(opt);
                                  setStepMenuOpen(false);
                                }}
                                className={`rounded-md border px-2 py-0.5 text-xs font-medium transition-colors ${active
                                  ? 'border-primary/40 bg-primary/15 text-primary'
                                  : 'border-border bg-muted/30 text-muted-foreground hover:text-foreground'
                                  }`}
                              >
                                ±{opt.label}
                              </button>
                            );
                          })}
                        </div>
                        <div className="border-t border-border/60 pt-2 space-y-1.5">
                          <div className="text-[11px] font-medium text-muted-foreground">
                            Custom step
                          </div>
                          <div className="flex items-center gap-1.5">
                            <input
                              type="number"
                              min={1}
                              max={365}
                              value={customStepAmount}
                              onChange={(e) => setCustomStepAmount(e.target.value)}
                              className="w-16 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground outline-none focus:ring-1 focus:ring-primary/50"
                            />
                            <select
                              value={customStepUnit}
                              onChange={(e) =>
                                setCustomStepUnit(e.target.value as 'm' | 'h' | 'd')
                              }
                              className="rounded-md border border-border bg-background px-1.5 py-1 text-xs text-foreground outline-none"
                            >
                              <option value="m">min</option>
                              <option value="h">hours</option>
                              <option value="d">days</option>
                            </select>
                            <button
                              type="button"
                              onClick={() => {
                                const n = Number(customStepAmount);
                                if (!Number.isFinite(n) || n <= 0) return;
                                const unitMs =
                                  customStepUnit === 'm'
                                    ? 60_000
                                    : customStepUnit === 'h'
                                      ? 3600_000
                                      : 86400_000;
                                setWindowStep({
                                  label: `${Math.round(n)}${customStepUnit}`,
                                  ms: Math.round(n) * unitMs,
                                });
                                setStepMenuOpen(false);
                              }}
                              className="ml-auto rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground hover:opacity-90"
                            >
                              Set
                            </button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </div>
                ) : null}
                {onJumpToLatest ? (
                  <button
                    type="button"
                    disabled={jumpingToLatest}
                    onClick={onJumpToLatest}
                    title="Jump time window to the most recent recorded data"
                    className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/30 px-2.5 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <SkipForward className="h-3 w-3" />
                    {jumpingToLatest ? 'Finding…' : 'Latest'}
                  </button>
                ) : null}
                {onLiveModeChange ? (
                  <button
                    type="button"
                    onClick={() => onLiveModeChange(!liveMode)}
                    title={liveMode ? 'Live updates active' : 'Enable live updates'}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${liveMode
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
                      : 'border-border bg-muted/30 text-muted-foreground hover:text-foreground'
                      }`}
                  >
                    <span
                      className={`h-2 w-2 rounded-full ${liveMode ? 'bg-emerald-500 animate-pulse' : 'bg-muted-foreground/40'
                        }`}
                    />
                    Live
                  </button>
                ) : null}
                {onRefresh ? (
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-8 w-8"
                    title="Refresh data"
                    onClick={onRefresh}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </Button>
                ) : null}
                {rangeDays !== 7 ||
                  customRange ||
                  customRangeOpen ||
                  isSourceFiltered ||
                  activeTab !== 'overview' ||
                  !compareSources ? (
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-8 w-8 text-muted-foreground hover:text-foreground"
                    title="Reset view to defaults (7d, Overview, All sources)"
                    onClick={() => {
                      setCustomRangeOpen(false);
                      setCustomEndLive(false);
                      onCustomRangeChange?.(null);
                      onRangeDaysChange?.(7);
                      setSelectedSourceIds([]);
                      setActiveTab('overview');
                      setCompareSources(true);
                    }}
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                  </Button>
                ) : null}
                {/* PDF button temporarily hidden
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  disabled
                  className="h-8 w-8 opacity-40 cursor-not-allowed"
                  title="Print/PDF (coming soon)"
                >
                  <Printer className="h-3.5 w-3.5" />
                </Button>
                */}
              </div>
            </div>

            {customRangeOpen ? (
              <div className="flex flex-wrap items-center gap-3 pt-1 text-xs">
                <div className="flex items-center gap-2 text-muted-foreground">
                  <span>From</span>
                  <DateTimeSplitInput
                    value={customFrom}
                    maxDate={customTo.split('T')[0]}
                    onChange={setCustomFrom}
                  />
                </div>
                <div className="flex items-center gap-2 text-muted-foreground">
                  <span>Until</span>
                  <DateTimeSplitInput
                    value={customTo}
                    minDate={customFrom.split('T')[0]}
                    disabled={customEndLive}
                    onChange={(next) => {
                      setCustomEndLive(false);
                      setCustomTo(next);
                    }}
                  />
                </div>
                <button
                  type="button"
                  onClick={() => {
                    const nextTo = toDatetimeLocalInput(new Date());
                    setCustomEndLive(false);
                    setCustomTo(nextTo);
                  }}
                  title="Set Until to current local time"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
                >
                  <Clock className="h-3 w-3" />
                  Set to Now
                </button>
                {(() => {
                  const appliedFrom = toDatetimeLocalInput(new Date(activeTimeWindow[0]));
                  const appliedTo = toDatetimeLocalInput(new Date(activeTimeWindow[1]));
                  const draftStartMs = new Date(customFrom).getTime();
                  const draftEndMs = customEndLive ? Date.now() : new Date(customTo).getTime();
                  const isInvalid =
                    Number.isNaN(draftStartMs) ||
                    Number.isNaN(draftEndMs) ||
                    draftStartMs >= draftEndMs;
                  const isDirty =
                    customFrom !== appliedFrom || (!customEndLive && customTo !== appliedTo);
                  return (
                    <div className="inline-flex items-center gap-2">
                      <button
                        type="button"
                        disabled={isInvalid}
                        onClick={() => applyCustomRange(customFrom, customTo, customEndLive)}
                        className={`inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1 text-xs font-medium text-primary-foreground transition-all hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 ${isDirty && !isInvalid ? 'ring-2 ring-primary/40' : 'opacity-75'
                          }`}
                      >
                        {isDirty && !isInvalid ? (
                          <span className="h-1.5 w-1.5 rounded-full bg-amber-300" />
                        ) : null}
                        Apply
                      </button>
                      {isInvalid ? (
                        <span className="text-[11px] text-destructive">
                          From must be before Until
                        </span>
                      ) : isDirty ? (
                        <span className="text-[11px] text-amber-500 dark:text-amber-400">
                          Not applied
                        </span>
                      ) : null}
                    </div>
                  );
                })()}
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
                <div className="inline-flex items-center gap-2">
                  <span className="opacity-70">Ctrl + Scroll to zoom · Double-click to reset</span>
                  <button
                    type="button"
                    onClick={() => setShowZoomControls((v) => !v)}
                    className={`rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${showZoomControls
                      ? 'border-primary/40 bg-primary/15 text-primary'
                      : 'border-border/40 text-muted-foreground/70 hover:text-muted-foreground'
                      }`}
                  >
                    Zoom controls
                  </button>
                  {workoutOverlayRanges.length > 0 ? (
                    <button
                      type="button"
                      onClick={() => setShowWorkoutMarkers((v) => !v)}
                      title="Show workout time bands on line charts"
                      className={`rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${showWorkoutMarkers
                        ? 'border-sky-500/40 bg-sky-500/15 text-sky-400'
                        : 'border-border/40 text-muted-foreground/70 hover:text-muted-foreground'
                        }`}
                    >
                      Workout markers
                    </button>
                  ) : null}
                </div>
                <div className="inline-flex items-center gap-2">
                  <div className="inline-flex items-center gap-1.5">
                    <Clock className="h-3 w-3 opacity-70" />
                    <span>
                      {new Date(activeTimeWindow[0]).toLocaleDateString('en-GB', {
                        day: '2-digit',
                        month: 'short',
                        year: 'numeric',
                      })}{' '}
                      {new Date(activeTimeWindow[0]).toLocaleTimeString('en-GB', {
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      })}{' '}
                      -{' '}
                      {new Date(activeTimeWindow[1]).toLocaleDateString('en-GB', {
                        day: '2-digit',
                        month: 'short',
                        year: 'numeric',
                      })}{' '}
                      {new Date(activeTimeWindow[1]).toLocaleTimeString('en-GB', {
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      })}
                    </span>
                  </div>
                  {onFullResolutionChange ? (
                    <button
                      type="button"
                      aria-pressed={fullResolution}
                      onClick={() => onFullResolutionChange(!fullResolution)}
                      title={
                        fullResolution
                          ? 'Full resolution active - click to switch back to auto downsampling'
                          : 'Auto downsampling (>48h) - click to load all raw points'
                      }
                      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${fullResolution
                          ? 'border-primary bg-primary text-primary-foreground'
                          : 'border-border/50 text-muted-foreground/70 hover:border-border hover:text-foreground'
                        }`}
                    >
                      {fullResolution ? <Check className="h-2.5 w-2.5" /> : null}
                      Full res
                    </button>
                  ) : null}
                </div>
              </div>
            )}
          </div>

          {effectiveTab === 'overview' ? (
            <div className="space-y-4">
              {kpiGroups.length > 0 ? (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
                  {kpiGroups.map((group) => {
                    const summary = summarizeGroup(group);
                    if (!summary) return null;
                    const dec = group.config.decimals ?? 0;
                    const valueText =
                      group.config.chartKind === 'blood_pressure' &&
                        summary.secondaryLatest !== undefined
                        ? `${formatNum(summary.primaryValue, 0)}/${formatNum(summary.secondaryLatest, 0)}`
                        : formatNum(summary.primaryValue, dec);
                    const delta = summary.delta;
                    const isNeutral = delta === undefined || Math.abs(delta) < 0.05;

                    return (
                      <button
                        key={group.config.metric}
                        type="button"
                        onClick={() => setActiveTab(group.config.category)}
                        className="surface-card p-3.5 text-left transition-colors hover:border-primary/40 flex flex-col gap-1"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate text-xs font-medium text-muted-foreground">
                            {group.config.shortLabel}
                          </span>
                          <div className="flex items-center gap-1">
                            {group.series.map((s) => (
                              <span
                                key={s.sourceId}
                                title={sourceMap.get(s.sourceId)?.label ?? s.sourceId}
                                className="inline-block h-2 w-2 rounded-full"
                                style={{
                                  backgroundColor: getSourceColor(
                                    s.sourceId,
                                    sourceMap.get(s.sourceId)?.color,
                                  ),
                                }}
                              />
                            ))}
                          </div>
                        </div>
                        <div className="flex items-baseline gap-1">
                          <span className="text-xl font-bold tracking-tight text-foreground">
                            {valueText}
                          </span>
                          {group.config.unit ? (
                            <span className="text-xs text-muted-foreground">
                              {group.config.unit}
                            </span>
                          ) : null}
                        </div>
                        <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
                          {isNeutral ? (
                            <>
                              <Minus className="h-3 w-3" />
                              <span>on baseline</span>
                            </>
                          ) : (
                            <>
                              {delta > 0 ? (
                                <ArrowUpRight className="h-3 w-3 text-emerald-600 dark:text-emerald-400" />
                              ) : (
                                <ArrowDownRight className="h-3 w-3 text-amber-600 dark:text-amber-400" />
                              )}
                              <span>
                                {delta > 0 ? '+' : ''}
                                {formatNum(delta, dec)} vs. 14d
                              </span>
                            </>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              ) : null}

              <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                {tabGroups.map((group) => renderChartCard(group))}
              </div>

              {renderSummaryTable(metricGroups, true)}
            </div>
          ) : effectiveTab === 'table' ? (
            renderSummaryTable(metricGroups, false)
          ) : (
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              {tabGroups.map((group) => renderChartCard(group))}
            </div>
          )}
        </div>
      </div>

      {/* Case Data */}
      {caseModalOpen ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => setCaseModalOpen(false)}
        >
          <div
            className="surface-card max-h-[88vh] w-full max-w-2xl overflow-y-auto overflow-x-hidden p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-border pb-3">
              <h2 className="text-base font-semibold text-foreground">Case Data & Study QR</h2>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() => setCaseModalOpen(false)}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-[minmax(0,1fr)_196px]">
              <div className="min-w-0 space-y-3 text-xs">
                <div>
                  <p className="mb-1.5 font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Patient
                  </p>
                  <div className="space-y-1.5">
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Patient ID</div>
                      <div className="font-mono text-foreground break-all">{meta.patientId}</div>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <div className="rounded-lg border border-border px-3 py-2">
                        <div className="text-[10px] uppercase text-muted-foreground">First Name</div>
                        <div className="font-medium text-foreground">{meta.firstName}</div>
                      </div>
                      <div className="rounded-lg border border-border px-3 py-2">
                        <div className="text-[10px] uppercase text-muted-foreground">Last Name</div>
                        <div className="font-medium text-foreground">{meta.lastName}</div>
                      </div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Birth Date</div>
                      <div className="font-medium text-foreground">
                        {meta.birthDate}
                        {patientAge !== null ? ` (${patientAge} yrs)` : ''}
                      </div>
                    </div>
                  </div>
                </div>

                <div>
                  <p className="mb-1.5 font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Case
                  </p>
                  <div className="space-y-1.5">
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Case ID</div>
                      <div className="font-mono text-foreground break-all">{meta.caseId}</div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Status</div>
                      <div className="font-medium text-foreground">{meta.status}</div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] uppercase text-muted-foreground">
                          Case Token
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            void navigator.clipboard?.writeText(meta.caseToken);
                            setCopiedToken(true);
                            setTimeout(() => setCopiedToken(false), 1500);
                          }}
                          className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                        >
                          <Copy className="h-3 w-3" />
                          {copiedToken ? 'Copied' : 'Copy'}
                        </button>
                      </div>
                      <div className="truncate font-mono text-foreground">{meta.caseToken}</div>
                    </div>
                  </div>
                </div>
              </div>

              <div className="flex flex-col items-center justify-start gap-2 rounded-xl border border-border bg-muted/20 p-3">
                <span className="text-[11px] font-medium text-muted-foreground">
                  App Pairing QR
                </span>
                {qrDataUrl ? (
                  <button
                    type="button"
                    onClick={() => setQrRevealed((v) => !v)}
                    aria-label={qrRevealed ? 'Hide QR code' : 'Reveal QR code'}
                    className="group relative h-36 w-36 overflow-hidden rounded-lg bg-white p-1.5 focus:outline-none focus:ring-2 focus:ring-primary/50"
                  >
                    <img
                      src={qrDataUrl}
                      alt="Case QR Code"
                      className={`h-full w-full select-none transition-all duration-200 ${qrRevealed ? 'blur-0' : 'blur-md scale-95 opacity-80'
                        }`}
                    />
                    {!qrRevealed ? (
                      <span className="absolute inset-0 flex items-center justify-center bg-black/25">
                        <span className="inline-flex items-center gap-1.5 rounded-full bg-background/95 px-2.5 py-1 text-[11px] font-medium text-foreground shadow-sm ring-1 ring-border">
                          <Eye className="h-3.5 w-3.5" />
                          Show QR
                        </span>
                      </span>
                    ) : null}
                  </button>
                ) : (
                  <div className="h-36 w-36 animate-pulse rounded-lg bg-muted" />
                )}
                {qrRevealed ? (
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => {
                        setQrRevealed(false);
                        setQrExpanded(false);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                    >
                      <EyeOff className="h-3 w-3" />
                      Hide QR
                    </button>
                    <button
                      type="button"
                      onClick={() => setQrExpanded(true)}
                      className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                    >
                      <Maximize2 className="h-3 w-3" />
                      Enlarge
                    </button>
                  </div>
                ) : null}
                <span className="text-center text-[10px] text-muted-foreground">
                  {qrRevealed
                    ? 'Scan in Wearables mobile app to link this case'
                    : 'Click to reveal QR code for pairing'}
                </span>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {caseModalOpen && qrRevealed && qrExpanded && qrDataUrl ? (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/75 p-4"
          onClick={() => setQrExpanded(false)}
        >
          <div
            className="surface-card flex flex-col items-center gap-3 p-6"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex w-full items-center justify-between gap-4">
              <span className="text-sm font-semibold text-foreground">App Pairing QR</span>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() => setQrExpanded(false)}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
            <img
              src={qrDataUrl}
              alt="Enlarged Case QR Code"
              className="w-[min(78vw,78vh,460px)] aspect-square rounded-xl bg-white p-3"
            />
            <span className="text-xs text-muted-foreground">
              Scan in Wearables mobile app to link this case
            </span>
          </div>
        </div>
      ) : null}
    </>
  );
}
