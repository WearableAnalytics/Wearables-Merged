import { useEffect, useMemo, useRef, useState } from 'react';
import type { EChartsOption } from 'echarts';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { EChartBox } from './EChartBox';
import { getMetricConfig, getSourceColor } from '../metricRegistry';
import type { MetricSeries, SourceInfo } from '../types';

type WorkoutSession = {
  key: string;
  sourceId: string;
  activityLabel: string;
  rawActivityType?: string;
  startMs: number;
  endMs: number;
  durationMins: number;
  sourceLabel: string;
  color: string;
};

type WorkoutChartMetric = {
  metric: string;
  label: string;
  unit: string;
  sourceLabel: string;
  color: string;
  chartType: 'line' | 'bar';
  points: Array<[number, number]>;
  avg: number | null;
  min: number | null;
  max: number | null;
};

type WorkoutTimelineCardProps = {
  workoutSeries: MetricSeries[];
  allSeries: MetricSeries[];
  sourceMap: Map<string, SourceInfo>;
  isDark: boolean;
  onInspectRange?: (range: [number, number]) => void;
  focusedWorkout?: {
    startMs: number;
    endMs?: number;
    sourceId?: string;
    label?: string;
    nonce: number;
  } | null;
};

/**
 * Aggregates cumulative points (distance, calories, steps) within a workout without double-counting
 * 
 */
function aggregateWorkoutCumulative(
  points: Array<{ tsMs: number; value: number }>,
  sessionStartMs: number,
): number {
  if (points.length === 0) return 0;
  // Deduplicate identical (timestamp~2s, value) replays
  const seen = new Set<string>();
  const deduped: Array<{ tsMs: number; value: number }> = [];
  for (const p of points) {
    const key = `${Math.round(p.tsMs / 2000)}:${Math.round(p.value * 100)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    deduped.push(p);
  }
  const startPts: number[] = [];
  const restPts: number[] = [];
  for (const p of deduped) {
    if (Math.abs(p.tsMs - sessionStartMs) <= 90_000) {
      startPts.push(p.value);
    } else {
      restPts.push(p.value);
    }
  }
  if (startPts.length === 0) {
    return restPts.reduce((acc, v) => acc + v, 0);
  }
  const startMax = Math.max(...startPts);
  if (restPts.length === 0) {
    return startMax;
  }
  const restSum = restPts.reduce((acc, v) => acc + v, 0);
  // If a point at session start already accounts for >= 40% of the intraday sum
  if (startMax >= restSum * 0.4) {
    return Math.max(startMax, restSum);
  }
  return startPts.reduce((acc, v) => acc + v, 0) + restSum;
}

const WINDOW_PAD_MS = 30_000;
const INITIAL_VISIBLE_SESSIONS = 6;

function formatMinutes(mins: number): string {
  const total = Math.round(mins);
  if (total < 60) return `${total}m`;
  const h = Math.floor(total / 60);
  const m = total % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

function formatWorkoutType(raw: string | undefined): string {
  if (!raw) return 'Workout';
  const cleaned = raw
    .trim()
    .replace(/^WORKOUT_ACTIVITY_TYPE_/i, '')
    .replace(/^ACTIVITY_TYPE_/i, '')
    .replace(/^EXERCISE_TYPE_/i, '');
  if (!cleaned || cleaned.toUpperCase() === 'OTHER' || cleaned.toUpperCase() === 'WORKOUT') {
    return 'Workout';
  }
  return cleaned
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

function formatPaceMinPerKm(minsPerKm: number): string {
  const totalSec = Math.round(minsPerKm * 60);
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${m}:${String(s).padStart(2, '0')} /km`;
}

function isSpeedSport(label: string): boolean {
  return /cycl|bik|swim|row|ski|skat|kayak|paddle/i.test(label);
}

function isPaceSport(label: string): boolean {
  return /run|walk|hik|jog|trail|treadmill/i.test(label);
}

function pointsInWindow(
  series: MetricSeries,
  startMs: number,
  endMs: number,
  excludeMidnightSummaries = false,
): Array<{ tsMs: number; value: number }> {
  const out: Array<{ tsMs: number; value: number }> = [];
  for (const pt of series.points) {
    const tsMs = new Date(pt.ts).getTime();
    if (!Number.isFinite(tsMs) || tsMs < startMs || tsMs > endMs) continue;
    if (!Number.isFinite(pt.value)) continue;
    if (excludeMidnightSummaries && tsMs % 86_400_000 === 0) continue;
    out.push({ tsMs, value: pt.value });
  }
  out.sort((a, b) => a.tsMs - b.tsMs);
  return out;
}

function isCumulativeMetricKey(metric: string): boolean {
  return (
    metric === 'STEPS' ||
    metric === 'CALORIES' ||
    metric.includes('CALORIE') ||
    metric.startsWith('ACTIVE_ENERGY') ||
    metric.includes('DISTANCE') ||
    metric.includes('FLIGHTS') ||
    metric.includes('FLOOR') ||
    metric === 'EXERCISE_MINUTES'
  );
}

function buildMiniChartOption(
  item: WorkoutChartMetric,
  startMs: number,
  endMs: number,
  isDark: boolean,
): EChartsOption {
  const textColor = isDark ? '#94a3b8' : '#64748b';
  const gridColor = isDark ? 'rgba(148, 163, 184, 0.14)' : 'rgba(148, 163, 184, 0.25)';

  return {
    animation: false,
    grid: { top: 14, right: 16, bottom: 24, left: 42 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: isDark ? 'rgba(15, 23, 42, 0.94)' : 'rgba(255, 255, 255, 0.96)',
      borderColor: isDark ? '#334155' : '#cbd5e1',
      textStyle: { color: isDark ? '#e2e8f0' : '#0f172a', fontSize: 11 },
      formatter: (params: unknown) => {
        const arr = Array.isArray(params) ? params : [params];
        const first = arr[0] as { value?: [number, number] } | undefined;
        if (!first?.value) return '';
        const [ts, val] = first.value;
        const timeStr = new Date(ts).toLocaleTimeString('en-GB', {
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
          hour12: false,
        });
        const rounded = Math.abs(val) >= 100 ? Math.round(val) : Math.round(val * 10) / 10;
        const unitSuffix = item.unit ? ` ${item.unit}` : '';
        return `<div style="font-size:11px"><div style="opacity:0.7">${timeStr}</div><div><strong>${rounded}${unitSuffix}</strong> ${item.label}</div></div>`;
      },
    },
    xAxis: {
      type: 'time',
      min: startMs,
      max: endMs,
      axisLine: { lineStyle: { color: gridColor } },
      axisTick: { show: false },
      axisLabel: {
        color: textColor,
        fontSize: 10,
        hideOverlap: true,
        formatter: (value: number) =>
          new Date(value).toLocaleTimeString('en-GB', {
            hour: '2-digit',
            minute: '2-digit',
            hour12: false,
          }),
      },
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value',
      scale: item.chartType === 'line',
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: textColor, fontSize: 10 },
      splitLine: { lineStyle: { color: gridColor } },
    },
    series: [
      {
        name: item.label,
        type: item.chartType,
        data: item.points,
        showSymbol: item.points.length <= 24,
        symbolSize: 4,
        smooth: item.chartType === 'line' ? 0.2 : false,
        lineStyle: item.chartType === 'line' ? { color: item.color, width: 2 } : undefined,
        itemStyle: { color: item.color },
        areaStyle:
          item.chartType === 'line'
            ? { color: item.color, opacity: isDark ? 0.14 : 0.1 }
            : undefined,
        markLine:
          item.chartType === 'line' && item.avg !== null
            ? {
                silent: true,
                symbol: ['none', 'none'],
                lineStyle: { color: textColor, type: 'dashed', width: 1, opacity: 0.6 },
                label: {
                  show: true,
                  position: 'insideEndTop',
                  color: textColor,
                  fontSize: 10,
                  formatter: `Avg ${Math.round(item.avg)}${item.unit ? ` ${item.unit}` : ''}`,
                },
                data: [{ yAxis: item.avg }],
              }
            : undefined,
      },
    ],
  };
}

function WorkoutDetailPanel({
  session,
  allSeries,
  sourceMap,
  isDark,
}: {
  session: WorkoutSession;
  allSeries: MetricSeries[];
  sourceMap: Map<string, SourceInfo>;
  isDark: boolean;
}) {
  const [selectedMetric, setSelectedMetric] = useState<string | null>(null);

  const details = useMemo(() => {
    const winStart = session.startMs - WINDOW_PAD_MS;
    const winEnd = session.endMs + WINDOW_PAD_MS;

    // Group series by metric, preferring the workout's own sourceId
    const byMetric = new Map<string, MetricSeries[]>();
    for (const s of allSeries) {
      if (
        s.metric === 'WORKOUT' ||
        s.metric.startsWith('SLEEP') ||
        s.metric === 'BLOOD_PRESSURE'
      ) {
        continue;
      }
      const list = byMetric.get(s.metric) ?? [];
      list.push(s);
      byMetric.set(s.metric, list);
    }

    const pickSeriesPoints = (
      metricCandidates: string[],
      allowCrossSourceFallback = false,
      excludeMidnightSummaries = false,
    ): {
      points: Array<{ tsMs: number; value: number }>;
      series: MetricSeries | null;
      isFallbackSource: boolean;
    } => {
      // First pass: same sourceId
      for (const m of metricCandidates) {
        const list = byMetric.get(m);
        if (!list) continue;
        const own = list.find((s) => s.sourceId === session.sourceId);
        if (own) {
          const pts = pointsInWindow(own, winStart, winEnd, excludeMidnightSummaries);
          if (pts.length > 0) return { points: pts, series: own, isFallbackSource: false };
        }
      }
      // Second pass (optional): any other source that has points in workout window
      if (allowCrossSourceFallback) {
        let best: {
          points: Array<{ tsMs: number; value: number }>;
          series: MetricSeries;
        } | null = null;
        for (const m of metricCandidates) {
          const list = byMetric.get(m);
          if (!list) continue;
          for (const s of list) {
            if (s.sourceId === session.sourceId) continue;
            const pts = pointsInWindow(s, winStart, winEnd, excludeMidnightSummaries);
            if (pts.length > 0 && (!best || pts.length > best.points.length)) {
              best = { points: pts, series: s };
            }
          }
        }
        if (best) return { ...best, isFallbackSource: true };
      }
      return { points: [], series: null, isFallbackSource: false };
    };

    const stats: Array<{ label: string; value: string; hint?: string }> = [
      { label: 'Duration', value: formatMinutes(session.durationMins) },
    ];

    // Distance
    const distPick = pickSeriesPoints(
      ['DISTANCE_WALKING_RUNNING', 'POLAR_WORKOUT_DISTANCE', 'DISTANCE'],
      false,
      true,
    );
    let totalDistMeters = 0;
    if (distPick.points.length > 0) {
      totalDistMeters = aggregateWorkoutCumulative(distPick.points, session.startMs);
      if (distPick.series?.unit?.toLowerCase() === 'km') {
        totalDistMeters *= 1000;
      }
      if (totalDistMeters > 0) {
        stats.push({
          label: 'Distance',
          value:
            totalDistMeters >= 1000
              ? `${(totalDistMeters / 1000).toFixed(2)} km`
              : `${Math.round(totalDistMeters)} m`,
        });
      }
    }

    // Pace (explicit metric if available, otherwise derived from distance + duration)
    const speedPick = pickSeriesPoints(['SPEED', 'RUNNING_SPEED', 'CYCLING_SPEED']);
    const pacePick = pickSeriesPoints(['PACE', 'RUNNING_PACE']);
    if (pacePick.points.length > 0) {
      const avgPace =
        pacePick.points.reduce((acc, p) => acc + p.value, 0) / pacePick.points.length;
      if (avgPace > 0) {
        stats.push({ label: 'Avg Pace', value: formatPaceMinPerKm(avgPace) });
      }
    } else if (speedPick.points.length > 0) {
      const avgSpeed =
        speedPick.points.reduce((acc, p) => acc + p.value, 0) / speedPick.points.length;
      if (avgSpeed > 0) {
        const unit = speedPick.series?.unit?.toLowerCase() ?? '';
        const kmh = unit === 'm/s' ? avgSpeed * 3.6 : avgSpeed;
        stats.push({ label: 'Avg Speed', value: `${kmh.toFixed(1)} km/h` });
      }
    } else if (totalDistMeters >= 100 && session.durationMins > 0) {
      const distKm = totalDistMeters / 1000;
      const hours = session.durationMins / 60;
      if (isSpeedSport(session.activityLabel)) {
        stats.push({ label: 'Avg Speed', value: `${(distKm / hours).toFixed(1)} km/h` });
      } else if (isPaceSport(session.activityLabel) || distKm >= 0.3) {
        const minsPerKm = session.durationMins / distKm;
        if (minsPerKm >= 1.5 && minsPerKm <= 30) {
          stats.push({ label: 'Avg Pace', value: formatPaceMinPerKm(minsPerKm) });
        }
      }
    }

    // Active Calories
    const calPick = pickSeriesPoints(
      ['CALORIES', 'ACTIVE_ENERGY_BURNED', 'POLAR_WORKOUT_ENERGY'],
      false,
      true,
    );
    if (calPick.points.length > 0) {
      const totalCal = aggregateWorkoutCumulative(calPick.points, session.startMs);
      if (totalCal > 0) {
        stats.push({ label: 'Calories', value: `${Math.round(totalCal)} kcal` });
      }
    }

    // Steps 
    const stepsPick = pickSeriesPoints(['STEPS'], false, true);
    if (stepsPick.points.length > 0) {
      const totalSteps = aggregateWorkoutCumulative(stepsPick.points, session.startMs);
      if (totalSteps > 0) {
        stats.push({ label: 'Steps', value: Math.round(totalSteps).toLocaleString('en-US') });
      }
    }

    // Heart Rate (avg & max)
    const hrPick = pickSeriesPoints(['HEART_RATE'], true);
    const polarMeanHr = pickSeriesPoints(['WORKOUT_MEAN_HR', 'POLAR_WORKOUT_MEAN_HR']);
    const polarMaxHr = pickSeriesPoints(['WORKOUT_MAX_HR', 'POLAR_WORKOUT_MAX_HR']);
    const hrSourceHint =
      hrPick.isFallbackSource && hrPick.series
        ? (sourceMap.get(hrPick.series.sourceId)?.label ?? hrPick.series.sourceId)
        : undefined;
    if (hrPick.points.length > 0) {
      const avgHr = hrPick.points.reduce((acc, p) => acc + p.value, 0) / hrPick.points.length;
      const maxHr = Math.max(...hrPick.points.map((p) => p.value));
      stats.push({
        label: 'Avg HR',
        value: `${Math.round(avgHr)} bpm`,
        hint: hrSourceHint,
      });
      if (hrPick.points.length > 1) {
        stats.push({
          label: 'Max HR',
          value: `${Math.round(maxHr)} bpm`,
          hint: hrSourceHint,
        });
      }
    } else {
      if (polarMeanHr.points.length > 0) {
        stats.push({ label: 'Avg HR', value: `${Math.round(polarMeanHr.points[0].value)} bpm` });
      }
      if (polarMaxHr.points.length > 0) {
        stats.push({ label: 'Max HR', value: `${Math.round(polarMaxHr.points[0].value)} bpm` });
      }
    }

    // Cardio Load
    const strainPick = pickSeriesPoints(['STRAIN', 'WORKOUT_STRAIN', 'CARDIO_LOAD', 'TRAINING_LOAD']);
    if (strainPick.points.length > 0) {
      const v = strainPick.points[strainPick.points.length - 1].value;
      stats.push({
        label: 'Cardio Load',
        value: v >= 10 ? v.toFixed(1) : v.toFixed(2),
      });
    }

    // Dynamic extra KPIs
    const handledMetrics = new Set([
      'DISTANCE_WALKING_RUNNING',
      'POLAR_WORKOUT_DISTANCE',
      'DISTANCE',
      'SPEED',
      'RUNNING_SPEED',
      'CYCLING_SPEED',
      'PACE',
      'RUNNING_PACE',
      'CALORIES',
      'ACTIVE_ENERGY_BURNED',
      'POLAR_WORKOUT_ENERGY',
      'STEPS',
      'HEART_RATE',
      'WORKOUT_MEAN_HR',
      'WORKOUT_MAX_HR',
      'POLAR_WORKOUT_MEAN_HR',
      'POLAR_WORKOUT_MAX_HR',
      'STRAIN',
      'WORKOUT_STRAIN',
      'CARDIO_LOAD',
      'TRAINING_LOAD',
      'EXERCISE_MINUTES',
    ]);
    for (const [metric, list] of byMetric.entries()) {
      if (handledMetrics.has(metric)) continue;
      const own = list.find((s) => s.sourceId === session.sourceId);
      if (!own) continue;
      const pts = pointsInWindow(own, winStart, winEnd, true);
      if (pts.length === 0) continue;
      const cfg = getMetricConfig(metric);
      const unit = cfg.unit || own.unit || '';
      const isCum = isCumulativeMetricKey(metric);
      const val = isCum
        ? pts.reduce((a, p) => a + p.value, 0)
        : pts.reduce((a, p) => a + p.value, 0) / pts.length;
      if (!Number.isFinite(val)) continue;
      const decimals = cfg.decimals ?? (Math.abs(val) >= 100 ? 0 : 1);
      const formatted =
        decimals === 0 ? Math.round(val).toLocaleString('en-US') : val.toFixed(decimals);
      stats.push({
        label: cfg.shortLabel || cfg.label,
        value: unit ? `${formatted} ${unit}` : formatted,
      });
    }

    // Build dynamic list of chartable metrics
    const chartMetrics: WorkoutChartMetric[] = [];
    for (const [metric, list] of byMetric.entries()) {
      const own = list.find((s) => s.sourceId === session.sourceId);
      let chosen: MetricSeries | undefined = own;
      let pts = own ? pointsInWindow(own, winStart, winEnd) : [];

      if (pts.length < 2 && metric === 'HEART_RATE') {
        for (const s of list) {
          if (s.sourceId === session.sourceId) continue;
          const candidate = pointsInWindow(s, winStart, winEnd);
          if (candidate.length > pts.length) {
            pts = candidate;
            chosen = s;
          }
        }
      }
      if (!chosen || pts.length < 2) continue;

      const cfg = getMetricConfig(metric);
      const src = sourceMap.get(chosen.sourceId);
      const values = pts.map((p) => p.value);
      const avg = values.reduce((a, b) => a + b, 0) / values.length;
      chartMetrics.push({
        metric,
        label: cfg.shortLabel || cfg.label,
        unit: cfg.unit || chosen.unit || '',
        sourceLabel: src?.label ?? chosen.sourceId,
        color: getSourceColor(chosen.sourceId, src?.color),
        chartType: isCumulativeMetricKey(metric) ? 'bar' : 'line',
        points: pts.map((p) => [p.tsMs, p.value]),
        avg,
        min: Math.min(...values),
        max: Math.max(...values),
      });
    }

    // Sort chartable metrics: Heart Rate first, then others
    chartMetrics.sort((a, b) => {
      if (a.metric === 'HEART_RATE') return -1;
      if (b.metric === 'HEART_RATE') return 1;
      return b.points.length - a.points.length;
    });

    return { stats, chartMetrics };
  }, [allSeries, session, sourceMap]);

  const activeChart =
    details.chartMetrics.find((m) => m.metric === selectedMetric) ??
    details.chartMetrics[0] ??
    null;

  const chartOption = useMemo(
    () =>
      activeChart
        ? buildMiniChartOption(activeChart, session.startMs, session.endMs, isDark)
        : null,
    [activeChart, isDark, session.endMs, session.startMs],
  );

  return (
    <div className="border-t border-border/50 bg-background/40 px-3 py-2.5 space-y-2.5">
      <div className="flex flex-wrap gap-1.5">
        {details.stats.map((st) => (
          <div
            key={st.label}
            title={st.hint ? `From ${st.hint}` : undefined}
            className="rounded-md border border-border/60 bg-muted/30 px-2.5 py-1 text-[11px]"
          >
            <span className="text-muted-foreground">{st.label}: </span>
            <span className="font-semibold tabular-nums text-foreground">{st.value}</span>
            {st.hint ? (
              <span className="ml-1 text-[10px] text-muted-foreground">({st.hint})</span>
            ) : null}
          </div>
        ))}
      </div>

      {activeChart && chartOption ? (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
            <div className="flex items-center gap-2">
              {details.chartMetrics.length > 1 ? (
                <select
                  aria-label="Workout chart metric"
                  value={activeChart.metric}
                  onChange={(e) => setSelectedMetric(e.target.value)}
                  className="rounded-md border border-border bg-background px-2 py-0.5 text-[11px] font-medium text-foreground outline-none focus:ring-1 focus:ring-primary/50"
                >
                  {details.chartMetrics.map((m) => (
                    <option key={m.metric} value={m.metric}>
                      {m.label}
                      {m.unit ? ` (${m.unit})` : ''}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="font-medium text-foreground">
                  {activeChart.label}
                  {activeChart.unit ? ` (${activeChart.unit})` : ''}
                </span>
              )}
              <span className="inline-flex items-center gap-1.5">
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: activeChart.color }}
                />
                <span>{activeChart.sourceLabel}</span>
              </span>
            </div>
            {activeChart.min !== null && activeChart.max !== null ? (
              <span className="inline-flex items-center gap-2 tabular-nums">
                <span>Min {Math.round(activeChart.min)}</span>
                <span className="h-2.5 w-px bg-border" />
                <span>
                  Max {Math.round(activeChart.max)}
                  {activeChart.unit ? ` ${activeChart.unit}` : ''}
                </span>
              </span>
            ) : null}
          </div>
          <EChartBox
            option={chartOption}
            height={145}
            isDark={isDark}
            showZoomControls={false}
          />
        </div>
      ) : (
        <p className="text-[11px] text-muted-foreground">
          No intraday sensor curve recorded during this workout window.
        </p>
      )}
    </div>
  );
}

export function WorkoutTimelineCard({
  workoutSeries,
  allSeries,
  sourceMap,
  isDark,
  onInspectRange,
  focusedWorkout,
}: WorkoutTimelineCardProps) {
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(() => new Set());
  const [highlightedKeys, setHighlightedKeys] = useState<Set<string>>(() => new Set());
  const [selectedSport, setSelectedSport] = useState<string | null>(null);
  const [showAllSessions, setShowAllSessions] = useState<boolean>(false);
  const rowRefs = useRef<Map<string, HTMLDivElement>>(new Map());

  const sessions = useMemo(() => {
    const deduped = new Map<string, WorkoutSession>();
    for (const s of workoutSeries) {
      const src = sourceMap.get(s.sourceId);
      const color = getSourceColor(s.sourceId, src?.color);
      const sourceLabel = src?.label ?? s.sourceId;
      for (let i = 0; i < s.points.length; i += 1) {
        const pt = s.points[i];
        const dur =
          typeof pt.durationMinutes === 'number' && pt.durationMinutes > 0
            ? pt.durationMinutes
            : pt.value > 0
              ? pt.value
              : 0;
        if (dur <= 0) continue;
        const startMs = new Date(pt.ts).getTime();
        if (!Number.isFinite(startMs)) continue;
        const startDt = new Date(startMs);
        const isLocalMidnight =
          startDt.getHours() === 0 &&
          startDt.getMinutes() === 0 &&
          startDt.getSeconds() === 0;
        const isUntypedMidnightSummary =
          s.sourceId === 'garmin' &&
          !pt.activityType &&
          (startMs % 86_400_000 === 0 || isLocalMidnight);
        if (isUntypedMidnightSummary) continue;

        const activityLabel = formatWorkoutType(pt.activityType);
        const dedupeKey = `${s.sourceId}|${Math.round(startMs / 60_000)}|${Math.round(dur)}`;
        const existing = deduped.get(dedupeKey);
        if (existing && (existing.activityLabel !== 'Workout' || activityLabel === 'Workout')) {
          continue;
        }
        deduped.set(dedupeKey, {
          key: dedupeKey,
          sourceId: s.sourceId,
          activityLabel,
          rawActivityType: pt.activityType,
          startMs,
          endMs: startMs + dur * 60_000,
          durationMins: dur,
          sourceLabel,
          color,
        });
      }
    }
    return Array.from(deduped.values()).sort((a, b) => b.startMs - a.startMs);
  }, [workoutSeries, sourceMap]);

  const bySport = useMemo(() => {
    const map = new Map<string, number>();
    for (const s of sessions) {
      map.set(s.activityLabel, (map.get(s.activityLabel) ?? 0) + 1);
    }
    return Array.from(map.entries()).sort((a, b) => b[1] - a[1]);
  }, [sessions]);

  const activeSport =
    selectedSport && bySport.some(([sport]) => sport === selectedSport)
      ? selectedSport
      : null;

  const filteredSessions = useMemo(
    () => (activeSport ? sessions.filter((s) => s.activityLabel === activeSport) : sessions),
    [activeSport, sessions],
  );

  const visibleSessions = showAllSessions
    ? filteredSessions
    : filteredSessions.slice(0, INITIAL_VISIBLE_SESSIONS);
  const hiddenCount = Math.max(0, filteredSessions.length - visibleSessions.length);

  const totalMins = filteredSessions.reduce((acc, s) => acc + s.durationMins, 0);
  const maxMins = Math.max(1, ...filteredSessions.map((s) => s.durationMins));

  const fmtDate = (ms: number) =>
    new Date(ms).toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
  const fmtTime = (ms: number) =>
    new Date(ms).toLocaleTimeString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });

  const toggleSession = (session: WorkoutSession) => {
    const willExpand = !expandedKeys.has(session.key);
    setExpandedKeys((prev) => {
      const next = new Set(prev);
      if (willExpand) next.add(session.key);
      else next.delete(session.key);
      return next;
    });
    if (willExpand && onInspectRange) {
      onInspectRange([session.startMs - 5 * 60_000, session.endMs + 5 * 60_000]);
    }
  };

  useEffect(() => {
    if (!focusedWorkout || sessions.length === 0) return;
    const { startMs, endMs, label } = focusedWorkout;
    const overlapping = sessions.filter((s) => {
      const labelsCompatible =
        !label ||
        s.activityLabel === label ||
        s.activityLabel === 'Workout' ||
        label === 'Workout';
      if (!labelsCompatible) return false;
      if (typeof endMs === 'number' && endMs > startMs) {
        const overlapMs = Math.min(s.endMs, endMs) - Math.max(s.startMs, startMs);
        if (overlapMs <= 0) return false;
        const unionMs = Math.max(s.endMs, endMs) - Math.min(s.startMs, startMs);
        return unionMs > 0 && overlapMs / unionMs >= 0.7;
      }
      return Math.abs(s.startMs - startMs) <= 2 * 60_000;
    });
    const matched =
      overlapping.length > 0
        ? overlapping
        : sessions.filter((s) => Math.abs(s.startMs - startMs) <= 2 * 60_000);
    if (matched.length === 0) return;
    setSelectedSport(null);
    const maxIdx = Math.max(...matched.map((s) => sessions.indexOf(s)));
    if (maxIdx >= INITIAL_VISIBLE_SESSIONS) {
      setShowAllSessions(true);
    }
    const targetKeys = new Set(matched.map((s) => s.key));
    setExpandedKeys(targetKeys);
    setHighlightedKeys(targetKeys);
    const first = matched[0];
    const minStart = Math.min(...matched.map((s) => s.startMs));
    const maxEnd = Math.max(...matched.map((s) => s.endMs));
    if (onInspectRange) {
      onInspectRange([minStart - 5 * 60_000, maxEnd + 5 * 60_000]);
    }
    const scrollTimer = setTimeout(() => {
      rowRefs.current.get(first.key)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 60);
    const glowTimer = setTimeout(() => {
      setHighlightedKeys(new Set());
    }, 1800);
    return () => {
      clearTimeout(scrollTimer);
      clearTimeout(glowTimer);
    };
  }, [focusedWorkout, sessions, onInspectRange]);

  return (
    <div className="space-y-3 pt-1">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <div className="flex flex-wrap items-center gap-2.5">
          <span>
            <strong className="text-foreground">{filteredSessions.length}</strong>{' '}
            {filteredSessions.length === 1 ? 'session' : 'sessions'}
          </span>
          <span className="h-3 w-px bg-border" />
          <span>
            <strong className="text-foreground">{formatMinutes(totalMins)}</strong> total
          </span>
          {filteredSessions.length > 0 ? (
            <>
              <span className="h-3 w-px bg-border" />
              <span className="text-[11px] opacity-75">Click a session for details</span>
            </>
          ) : null}
        </div>
        {bySport.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            {activeSport ? (
              <button
                type="button"
                onClick={() => {
                  setSelectedSport(null);
                  setShowAllSessions(false);
                }}
                className="rounded-full border border-border/70 bg-muted/30 px-2 py-0.5 text-[11px] text-muted-foreground hover:text-foreground transition-colors"
              >
                All ({sessions.length})
              </button>
            ) : null}
            {bySport.slice(0, 6).map(([sport, count]) => {
              const isActive = activeSport === sport;
              return (
                <button
                  key={sport}
                  type="button"
                  onClick={() => {
                    setSelectedSport(isActive ? null : sport);
                    setShowAllSessions(false);
                  }}
                  title={isActive ? 'Clear sport filter' : `Filter by ${sport}`}
                  className={`rounded-full border px-2 py-0.5 text-[11px] transition-colors ${
                    isActive
                      ? 'border-primary bg-primary/15 font-medium text-primary'
                      : 'border-border/70 bg-muted/30 text-foreground hover:bg-muted/60'
                  }`}
                >
                  {sport} ({count})
                </button>
              );
            })}
          </div>
        ) : null}
      </div>

      <div className="space-y-1.5">
        {visibleSessions.map((s) => {
          const widthPct = Math.max(8, Math.round((s.durationMins / maxMins) * 100));
          const isExpanded = expandedKeys.has(s.key);
          const isHighlighted = highlightedKeys.has(s.key);
          return (
            <div
              key={s.key}
              ref={(el) => {
                if (el) rowRefs.current.set(s.key, el);
                else rowRefs.current.delete(s.key);
              }}
              className={`overflow-hidden rounded-lg border transition-all duration-500 ${
                isHighlighted
                  ? 'border-sky-400 bg-sky-500/10 ring-2 ring-sky-400/60 shadow-[0_0_22px_rgba(56,189,248,0.35)]'
                  : isExpanded
                    ? 'border-primary/40 bg-muted/30'
                    : 'border-border/60 bg-muted/20 hover:bg-muted/35'
              }`}
            >
              <button
                type="button"
                onClick={() => toggleSession(s)}
                aria-expanded={isExpanded}
                className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-3 py-2 text-left text-xs sm:grid-cols-[170px_1fr_auto]"
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  {isExpanded ? (
                    <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  )}
                  <div className="min-w-0">
                    <div className="truncate font-medium text-foreground">{s.activityLabel}</div>
                    <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                      <span>{fmtDate(s.startMs)}</span>
                      <span className="h-2.5 w-px bg-border" />
                      <span className="tabular-nums">
                        {fmtTime(s.startMs)} - {fmtTime(s.endMs)}
                      </span>
                    </div>
                  </div>
                </div>
                <div className="hidden sm:block">
                  <div className="h-2 w-full rounded-full bg-muted/50 overflow-hidden">
                    <div
                      className="h-full rounded-full"
                      style={{
                        width: `${widthPct}%`,
                        backgroundColor: s.color,
                        opacity: 0.85,
                      }}
                    />
                  </div>
                </div>
                <div className="flex items-center gap-2.5 text-right">
                  <span className="font-semibold tabular-nums text-foreground">
                    {formatMinutes(s.durationMins)}
                  </span>
                  <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                    <span
                      className="h-2 w-2 rounded-full"
                      style={{ backgroundColor: s.color }}
                    />
                    <span className="hidden md:inline">{s.sourceLabel}</span>
                  </span>
                </div>
              </button>

              {isExpanded ? (
                <WorkoutDetailPanel
                  session={s}
                  allSeries={allSeries}
                  sourceMap={sourceMap}
                  isDark={isDark}
                />
              ) : null}
            </div>
          );
        })}
      </div>

      {filteredSessions.length > INITIAL_VISIBLE_SESSIONS ? (
        <div className="flex justify-center pt-0.5">
          <button
            type="button"
            onClick={() => setShowAllSessions((v) => !v)}
            className="rounded-md border border-border/70 bg-muted/25 px-3 py-1 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
          >
            {showAllSessions
              ? 'Show less'
              : `Show all ${filteredSessions.length} sessions (+${hiddenCount})`}
          </button>
        </div>
      ) : null}
    </div>
  );
}
