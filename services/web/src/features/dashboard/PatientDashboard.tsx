import { useEffect, useEffectEvent, useMemo, useRef, useState, type ReactNode } from 'react';
import type { EChartsOption, SeriesOption } from 'echarts';
import QRCode from 'qrcode';
import {
  CalendarRange,
  Check,
  Clock,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  Maximize2,
  Pencil,
  // Printer,
  QrCode,
  RefreshCw,
  SkipForward,
  Table2,
  UserRound,
  X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useTheme } from '@/context/ThemeContext';
import { EChartBox } from './EChartBox';
import {
  CATEGORY_LABELS,
  CATEGORY_ORDER,
  getMetricConfig,
  getSourceColor,
  type MetricConfig,
} from './metricRegistry';
import { comparisonText, dayCount, formatNum, midnight, previousFortnight, summarizeSeries, type SeriesSummary, type TimeWindow } from './measurementQuality';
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
  onLoadHistory?: (range: TimeWindow, signal: AbortSignal) => Promise<DashboardPayload>;
  patientMeta?: PatientSidebarMeta;
  rangeDays: number;
  onRangeDaysChange?: (days: number) => void;
  pending?: boolean;
  onCustomRangeChange?: (range: { start: Date; end: Date } | null) => void;
  onJumpToLatest?: () => number | undefined | Promise<number | undefined>;
  jumpingToLatest?: boolean;
  onRefresh?: () => void;
  onSaveNotes?: (notes: string) => void;
  grafanaUrl?: string;
  sidebarFooter?: ReactNode;
};

type MetricGroup = {
  key: string;
  summaries: SeriesSummary[];
  config: MetricConfig;
  series: MetricSeries[];
};

type ActiveTab = 'overview' | MetricCategory | 'table';

const RANGE_OPTIONS = [
  { label: '24h', days: 1 },
  { label: '7d', days: 7 },
  { label: '14d', days: 14 },
  { label: '30d', days: 30 },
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

function formatReadingAge(iso: string): string {
  const diffMs = Date.now() - Date.parse(iso);
  if (diffMs < 0) return 'future date';
  const mins = Math.round(diffMs / 60_000);
  if (mins < 2) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return `${hrs}h ago`;
  return `${Math.round(hrs / 24)}d ago`;
}

function formatMinutes(totalMins: number): string {
  const h = Math.floor(Math.round(totalMins) / 60);
  const m = Math.round(totalMins) % 60;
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
      className={`relative inline-flex items-center rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground ${
        disabled ? 'opacity-50' : ''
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

      {timeOpen && !disabled ? (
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
                    className={`w-full rounded px-1.5 py-1 text-center text-xs transition-colors ${
                      active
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
                    className={`w-full rounded px-1.5 py-1 text-center text-xs transition-colors ${
                      active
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
  if (points.length < 2) return points;
  const diffs: number[] = [];
  for (let i = 1; i < points.length; i += 1) {
    const d = points[i][0] - points[i - 1][0];
    if (d > 0) diffs.push(d);
  }
  if (diffs.length === 0) return points;
  diffs.sort((a, b) => a - b);
  const medianStep = diffs[Math.floor(diffs.length / 2)];
  const gapThreshold = Math.max(medianStep * 2.5, 1000 * 60 * 60 * 5);

  const out: Array<[number, number | null]> = [points[0]];
  for (let i = 1; i < points.length; i += 1) {
    const prev = points[i - 1];
    const curr = points[i];
    if (curr[0] >= midnight(prev[0], 2) || curr[0] - prev[0] > gapThreshold) {
      out.push([prev[0] + Math.floor((curr[0] - prev[0]) / 2), null]);
    }
    out.push(curr);
  }
  return out;
}

type SleepBlock = {
  stage: SleepStage;
  rowIndex: number;
  startMs: number;
  endMs: number;
  durationMins: number;
};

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

function buildChartOption(
  group: MetricGroup,
  sourceMap: Map<string, SourceInfo>,
  isDark: boolean,
  timeWindow: [number, number],
): EChartsOption {
  const { config, series } = group;
  const axisColor = isDark ? '#94a3b8' : '#64748b';
  const splitLineColor = isDark ? 'rgba(148,163,184,0.12)' : 'rgba(15,23,42,0.08)';
  const tooltipBg = isDark ? '#0f172a' : '#ffffff';
  const tooltipBorder = isDark ? '#334155' : '#e2e8f0';
  const tooltipText = isDark ? '#f8fafc' : '#0f172a';

  if (config.chartKind === 'hypnogram') {
    const primary = series[0];
    const { blocks } = computeSleepBlocks(primary);
    const blockData = blocks.map((b, idx) => ({
      value: [
        b.rowIndex,
        b.startMs,
        b.endMs,
        b.durationMins,
        idx + 1 < blocks.length ? blocks[idx + 1].rowIndex : -1,
      ],
      stage: b.stage,
      itemStyle: { color: SLEEP_STAGE_META[b.stage].color },
    }));

    return {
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

  const echartsSeries: SeriesOption[] = [];

  for (const s of series) {
    const src = sourceMap.get(s.sourceId);
    const color = getSourceColor(s.sourceId, src?.color);
    const rawPts: Array<[number, number]> = s.points
      .map((pt): [number, number] => [new Date(pt.ts).getTime(), pt.value])
      .sort((a, b) => a[0] - b[0]);

    if (s.unidentified) {
      echartsSeries.push({
        name: (src?.label ?? 'Unknown') + ' · unverified', type: 'scatter',
        itemStyle: { color }, symbolSize: 5, data: rawPts,
      });
    } else if (config.chartKind === 'bar') {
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
        smooth: false,
        connectNulls: false,
        showSymbol: rawPts.length <= 20,
        symbolSize: 5,
        itemStyle: { color },
        lineStyle: { width: 2, color },
        areaStyle: series.length === 1 ? { color, opacity: 0.08 } : undefined,
        data: insertGapsForLine(rawPts),
      });
    }
  }

  return {
    tooltip: {
      trigger: 'axis',
      axisPointer: config.kpiMode === 'daily_sum' ? {
        type: 'shadow', label: { formatter: ({ value }) => dayLabel(Number(value)) },
      } : undefined,
      backgroundColor: tooltipBg,
      borderColor: tooltipBorder,
      textStyle: { color: tooltipText, fontSize: 12 },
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
      echartsSeries.length > 1
        ? {
            top: 0,
            right: 8,
            itemWidth: 12,
            itemHeight: 8,
            textStyle: { color: axisColor, fontSize: 11 },
          }
        : undefined,
    grid: { top: echartsSeries.length > 1 ? 28 : 14, right: 16, bottom: 26, left: 44 },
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

function dayLabel(day: number) {
  return new Date(day).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
}

function valueLabel(config: MetricConfig, summary: SeriesSummary) {
  if (summary.primaryValue === undefined) return '—';
  const value = formatNum(summary.primaryValue, config.decimals);
  const primary = config.chartKind === 'blood_pressure' && summary.secondaryLatest !== undefined
    ? value + '/' + formatNum(summary.secondaryLatest) : value;
  return config.unit ? primary + ' ' + config.unit : primary;
}

function methodLabel(config: MetricConfig, summary: SeriesSummary) {
  if (summary.chart.issue) return summary.chart.issue;
  if (summary.chart.unidentified) return 'Latest · unverified source';
  if (config.kpiMode !== 'daily_sum') return config.kpiMode === 'latest' ? 'Latest' : 'Mean of daily averages';
  if (summary.lastDay === undefined) return 'No readings';
  return dayLabel(summary.lastDay) + (summary.partial ? ' · partial day' : ' · reported total');
}

function comparisonLabel(config: MetricConfig, summary: SeriesSummary) {
  if (config.chartKind === 'blood_pressure' || summary.chart.issue) return '—';
  if (summary.chart.unidentified) return 'Unknown source';
  if (!summary.chart.unit) return 'Missing unit';
  if (summary.baseline === undefined) return 'Insufficient history';
  return formatNum(summary.baseline, config.decimals) + (config.unit ? ' ' + config.unit : '');
}

export function PatientDashboard({
  data,
  onLoadHistory,
  patientMeta,
  rangeDays,
  onRangeDaysChange,
  pending = false,
  onCustomRangeChange,
  onJumpToLatest,
  jumpingToLatest = false,
  onRefresh,
  onSaveNotes,
  grafanaUrl,
  sidebarFooter,
}: PatientDashboardProps) {
  const { isDark } = useTheme();
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<ActiveTab>('overview');

  // Custom date range state
  const [customRangeOpen, setCustomRangeOpen] = useState<boolean>(false);
  const [customFrom, setCustomFrom] = useState<string>(() =>
    toDatetimeLocalInput(new Date(Date.now() - 7 * 86400_000)),
  );
  const [customTo, setCustomTo] = useState<string>(() => toDatetimeLocalInput(new Date()));
  const [customEndLive, setCustomEndLive] = useState<boolean>(true);
  const [liveNowMs, setLiveNowMs] = useState<number>(() => Date.now());

  // Only the picker writes the range. Reflecting parent updates back into the
  // picker used to disable live updates and could undo "Latest".
  const customWindowMs = useMemo<TimeWindow | null>(() => {
    if (!customRangeOpen) return null;
    const start = Date.parse(customFrom);
    const end = customEndLive ? liveNowMs : Date.parse(customTo);
    return start < end ? [start, end] : null;
  }, [customRangeOpen, customFrom, customTo, customEndLive, liveNowMs]);

  useEffect(() => {
    if (!customRangeOpen) onCustomRangeChange?.(null);
    else if (customWindowMs) onCustomRangeChange?.({
      start: new Date(customWindowMs[0]), end: new Date(customWindowMs[1]),
    });
  }, [customRangeOpen, customWindowMs, onCustomRangeChange]);

  useEffect(() => {
    if (!customRangeOpen || !customEndLive) return;
    const id = window.setInterval(() => {
      const now = new Date();
      setLiveNowMs(now.getTime());
      setCustomTo(toDatetimeLocalInput(now));
    }, 60_000);
    return () => window.clearInterval(id);
  }, [customRangeOpen, customEndLive]);

  const jumpToLatest = async () => {
    const ms = await onJumpToLatest?.();
    if (ms === undefined) return;
    // Include the complete final day for records timestamped at interval start.
    const end = Math.min(midnight(ms, 1), Math.ceil(Date.now() / 60_000) * 60_000);
    setCustomFrom(toDatetimeLocalInput(new Date(midnight(ms, 1 - rangeDays))));
    setCustomTo(toDatetimeLocalInput(new Date(end)));
    setCustomEndLive(false);
    setCustomRangeOpen(true);
  };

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

  const invalidWindow = customRangeOpen && !customWindowMs;
  const activeTimeWindow = useMemo<[number, number]>(() => {
    if (data.window) return data.window;
    if (customWindowMs) return customWindowMs;
    const endMs = data.generatedAt ? new Date(data.generatedAt).getTime() : Date.now();
    return [endMs - rangeDays * 86400_000, endMs];
  }, [customWindowMs, data.window, data.generatedAt, rangeDays]);

  const resolvedGrafanaUrl = useMemo(() => {
    if (!grafanaUrl) return null;
    try {
      const url = new URL(grafanaUrl, window.location.origin);
      const [fromMs, toMs] = activeTimeWindow;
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
  }, [grafanaUrl, activeTimeWindow, customRangeOpen, customEndLive, isDark]);

  const [compare, setCompare] = useState(false);
  const [history, setHistory] = useState<{
    patient: string; end: number; series: MetricSeries[] | null;
  }>();
  const [historyStart, historyEnd] = previousFortnight(activeTimeWindow[0]);
  const loadHistory = useEffectEvent((signal: AbortSignal) =>
    onLoadHistory?.([historyStart, historyEnd], signal),
  );
  const prior = compare && history?.patient === data.patientId && history.end === historyEnd
    ? history.series : undefined;
  const shouldCompare = compare && prior === undefined && !invalidWindow && data.series.length > 0;
  useEffect(() => {
    if (!shouldCompare) return;
    const controller = new AbortController();
    const update = (series: MetricSeries[] | null) => {
      if (!controller.signal.aborted) setHistory({ patient: data.patientId, end: historyEnd, series });
    };
    void loadHistory(controller.signal)?.then(
      result => update(result.patientId === data.patientId ? result.series : null),
      () => update(null),
    );
    return () => controller.abort();
  }, [shouldCompare, data.patientId, historyEnd]);
  const comparing = Boolean(prior);
  const daysInWindow = dayCount(activeTimeWindow);
  const metricGroups = useMemo<MetricGroup[]>(() => {
    if (invalidWindow) return [];
    const groups = new Map<string, MetricGroup>();
    const historyBySeries = new Map(prior?.map(s => [JSON.stringify([s.metric, s.sourceId]), s]));
    for (const s of data.series) {
      if (selectedSourceId !== null && s.sourceId !== selectedSourceId) continue;
      const config = getMetricConfig(s.metric, s.label, s.unit);
      const summary = summarizeSeries(s, activeTimeWindow, historyBySeries.get(JSON.stringify([s.metric, s.sourceId])));
      if (!summary.chart.points.length && !summary.chart.issue) continue;
      // Blood pressure and sleep charts each have their own axes for a single source.
      const separate = config.chartKind === 'blood_pressure' || config.chartKind === 'hypnogram';
      const key = JSON.stringify([s.metric, config.unit, separate ? s.sourceId : null]);
      const group: MetricGroup = groups.get(key) ?? { key, config, series: [], summaries: [] };
      group.summaries.push(summary);
      if (summary.chart.points.length) group.series.push(summary.chart);
      groups.set(key, group);
    }
    return [...groups.values()].sort((a, b) => a.config.order - b.config.order);
  }, [data.series, selectedSourceId, activeTimeWindow, prior, invalidWindow]);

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
  const renderChartCard = (group: MetricGroup) => {
    const option = group.series.length ? buildChartOption(group, sourceMap, isDark, activeTimeWindow) : null;
    const isWide = group.config.chartKind === 'hypnogram';
    const singleSource =
      group.series.length === 1
        ? sourceMap.get(group.series[0].sourceId)?.label ?? group.series[0].sourceId
        : null;
    const sleepSummary =
      group.config.chartKind === 'hypnogram' && group.series.length
        ? computeSleepBlocks(group.series[0])
        : null;

    return (
      <div
        key={group.key}
        className={`surface-card p-4 ${isWide ? 'xl:col-span-2' : ''}`}
      >
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-sm font-semibold text-foreground">{group.config.label}{sleepSummary && singleSource ? ' · ' + singleSource : ''}</h3>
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
              {singleSource ? ` · ${singleSource}` : ''}
            </span>
          )}
        </div>
        {group.summaries.filter(s => s.chart.issue).map(({ chart }) => (
          <p key={chart.sourceId} className="mb-2 rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground">
            {sourceMap.get(chart.sourceId)?.label} · {chart.issue}. Summary withheld.
          </p>
        ))}
        {option && <EChartBox
          option={option}
          height={isWide ? 220 : 250}
          group={group.config.chartKind === 'hypnogram' ? undefined : 'patient-dashboard'}
          isDark={isDark}
        />}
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
        <p className="mb-2 text-[11px] text-muted-foreground">
          Day counts include partial dates. Totals cover only recorded intervals.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-border text-muted-foreground">
                <th className="py-2 pr-4 font-medium">Metric</th>
                <th className="py-2 pr-4 font-medium">Result</th>
                <th className="py-2 pr-4 font-medium">Min–max</th>
                {comparing && <th className="py-2 pr-4 font-medium">Prior 14 days</th>}
                <th className="py-2 pr-4 font-medium">Source</th>
                <th className="py-2 text-right font-medium">Days with data</th>
                {!compact && <th className="py-2 pl-4 text-right font-medium">Readings</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {rows.flatMap(({ key, config, summaries }) => summaries.map(summary => {
                const source = sourceMap.get(summary.chart.sourceId);
                const range = summary.min === undefined || summary.max === undefined ? '—'
                  : formatNum(summary.min, config.decimals) + '–' + formatNum(summary.max, config.decimals)
                    + (config.chartKind === 'blood_pressure' ? ' systolic' : '');
                return (
                  <tr key={key + summary.chart.sourceId} className="text-foreground">
                    <td className="py-2 pr-4 font-medium">
                      <button
                        type="button"
                        onClick={() => setActiveTab(config.category)}
                        className="text-left hover:text-primary hover:underline"
                      >
                        {config.label}
                      </button>
                    </td>
                    <td className="py-2 pr-4">
                      <span className="font-semibold">{valueLabel(config, summary)}</span>
                      <div className="text-[11px] text-muted-foreground">{methodLabel(config, summary)}</div>
                    </td>
                    <td className="py-2 pr-4 text-muted-foreground">{range}</td>
                    {comparing && (
                      <td className="py-2 pr-4 text-muted-foreground">{comparisonLabel(config, summary)}</td>
                    )}
                    <td className="py-2 pr-4 text-muted-foreground">
                      {source?.label ?? 'Unknown'}{source?.unidentified && ' · unverified'}
                    </td>
                    <td className="py-2 text-right tabular-nums text-muted-foreground">
                      {summary.chart.issue ? '—' : summary.days + ' / ' + daysInWindow}
                    </td>
                    {!compact && <td className="py-2 pl-4 text-right tabular-nums">{summary.count}</td>}
                  </tr>
                );
              }))}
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
                  <p className="truncate text-xs text-muted-foreground">{meta.birthDate}</p>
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
              {selectedSourceId !== null ? (
                <button
                  type="button"
                  onClick={() => setSelectedSourceId(null)}
                  className="text-[11px] font-medium text-primary hover:underline"
                >
                  Show all
                </button>
              ) : null}
            </div>

            <div className="space-y-1">
              {data.sources.map((src) => {
                const color = getSourceColor(src.id, src.color);
                const isSelected = selectedSourceId === src.id;
                const isDimmed = selectedSourceId !== null && !isSelected;
                return (
                  <button
                    key={src.id}
                    aria-pressed={isSelected}
                    title={'Latest reading in range · ' + new Date(src.lastReadingAt).toLocaleString()}
                    type="button"
                    disabled={!hasMultipleSources && selectedSourceId === null}
                    onClick={() =>
                      setSelectedSourceId((prev) => (prev === src.id ? null : src.id))
                    }
                    className={`w-full rounded-lg px-2.5 py-2 text-left transition-colors ${
                      isSelected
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
                          {formatReadingAge(src.lastReadingAt)}
                        </span>
                      )}
                    </div>
                    {src.deviceHint ? (
                      <p className="mt-0.5 pl-4 text-[11px] text-muted-foreground truncate">
                        {src.deviceHint}
                      </p>
                    ) : null}
                  </button>
                );
              })}
            </div>

            <p className="border-t border-border/60 pt-2.5 text-[11px] leading-relaxed text-muted-foreground">
              Times show the latest reading in this range. {hasMultipleSources && 'Sources are shown separately. Select one to filter.'}
            </p>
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
                  className={`px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${
                    effectiveTab === 'overview'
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
                      className={`px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${
                        isActive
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
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${
                    effectiveTab === 'table'
                      ? 'text-foreground bg-muted/70'
                      : 'text-muted-foreground hover:text-foreground hover:bg-muted/40'
                  }`}
                >
                  <Table2 className="h-3.5 w-3.5" />
                  Table
                </button>
              </nav>

              <div className="flex items-center gap-1.5">
                {onRangeDaysChange ? (
                  <div className="inline-flex rounded-lg border border-border bg-muted/30 p-0.5">
                    {RANGE_OPTIONS.map((opt) => (
                      <button
                        key={opt.days}
                        type="button"
                        onClick={() => {
                          setCustomRangeOpen(false);
                          onCustomRangeChange?.(null);
                          onRangeDaysChange(opt.days);
                        }}
                        className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                          !customRangeOpen && rangeDays === opt.days
                            ? 'bg-primary text-primary-foreground'
                            : 'text-muted-foreground hover:text-foreground'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => {
                        const next = !customRangeOpen;
                        setCustomRangeOpen(next);
                        if (next) {
                          const now = Date.now();
                          setCustomFrom(toDatetimeLocalInput(new Date(now - rangeDays * 86400_000)));
                          setCustomTo(toDatetimeLocalInput(new Date(now)));
                          setLiveNowMs(now);
                          setCustomEndLive(true);
                        }
                      }}
                      className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                        customRangeOpen
                          ? 'bg-primary text-primary-foreground'
                          : 'text-muted-foreground hover:text-foreground'
                      }`}
                    >
                      <CalendarRange className="h-3 w-3" />
                      Custom
                    </button>
                  </div>
                ) : null}
                {onJumpToLatest ? (
                  <button
                    type="button"
                    disabled={jumpingToLatest}
                    onClick={() => void jumpToLatest()}
                    title="Jump to the latest reading in the last 30 days"
                    className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/30 px-2.5 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <SkipForward className="h-3 w-3" />
                    {jumpingToLatest ? 'Finding…' : 'Latest'}
                  </button>
                ) : null}
                {onRefresh ? (
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-8 w-8"
                    title="Refresh data"
                    onClick={() => {
                      setHistory(undefined);
                      onRefresh();
                    }}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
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
                    const next = !customEndLive;
                    setCustomEndLive(next);
                    if (next) {
                      const now = new Date();
                      setLiveNowMs(now.getTime());
                      setCustomTo(toDatetimeLocalInput(now));
                    }
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors ${
                    customEndLive
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
                      : 'border-border text-muted-foreground hover:text-foreground'
                  }`}
                >
                  <span
                    className={`h-2 w-2 rounded-full ${
                      customEndLive ? 'bg-emerald-500 animate-pulse' : 'bg-muted-foreground/40'
                    }`}
                  />
                  {customEndLive ? 'Live (Now, 1m)' : 'Set to Now'}
                </button>
              </div>
            ) : null}
          </div>

          {!pending && !metricGroups.length && (
            <p role="status" className="surface-card p-4 text-sm text-muted-foreground">
              {invalidWindow ? 'Choose an end time after the start.'
                : selectedSourceId !== null ? 'No readings for this source in this range. Choose Show all to see other sources.'
                : 'No readings in this range. Try Latest or a different date range.'}
            </p>
          )}
          {metricGroups.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>Local days · {Intl.DateTimeFormat().resolvedOptions().timeZone} · Missing days are excluded.</span>
              {onLoadHistory && (
                <button type="button" aria-pressed={compare} className="font-medium text-primary hover:underline"
                  onClick={() => { setHistory(undefined); setCompare(value => !value); }}>
                  {compare ? 'Hide comparison' : 'Compare previous 14 days'}
                </button>
              )}
              {compare && <p role="status" className="w-full">
                {prior === null ? 'History unavailable. Current readings are still shown.'
                  : !prior ? 'Loading earlier readings…'
                  : 'Baseline · ' + dayLabel(historyStart) + ' – ' + dayLabel(historyEnd - 1) +
                    '. Requires readings on all 14 days from the same source. Each day counts equally.'}
              </p>}
            </div>
          )}
          {effectiveTab === 'overview' ? (
            <div className="space-y-4">
              {kpiGroups.length > 0 ? (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
                  {kpiGroups.map(({ key, config, summaries }) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setActiveTab(config.category)}
                      className="surface-card flex min-w-0 flex-col gap-1.5 p-3.5 text-left transition-colors hover:border-primary/40"
                    >
                      <span className="text-xs font-medium text-muted-foreground">{config.shortLabel}</span>
                      {summaries.map(summary => {
                        const id = summary.chart.sourceId;
                        const src = sourceMap.get(id);
                        return (
                          <div key={id} className="w-full space-y-0.5 border-t border-border/60 pt-1.5 first-of-type:border-0 first-of-type:pt-0">
                            <div className="text-lg font-semibold leading-tight tracking-tight tabular-nums">
                              {valueLabel(config, summary)}
                            </div>
                            <div className="text-[11px] text-muted-foreground">{methodLabel(config, summary)}</div>
                            <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                              <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: getSourceColor(id, src?.color) }} />
                              <span className="truncate">{src?.label ?? 'Unknown'}</span>
                            </div>
                            {comparing && !summary.chart.issue && config.chartKind !== 'blood_pressure' && (
                              <div className="text-[11px] text-muted-foreground">
                                {comparisonText(summary, config.decimals)}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </button>
                  ))}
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
                      <div className="font-medium text-foreground">{meta.birthDate}</div>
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
                      className={`h-full w-full select-none transition-all duration-200 ${
                        qrRevealed ? 'blur-0' : 'blur-md scale-95 opacity-80'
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
