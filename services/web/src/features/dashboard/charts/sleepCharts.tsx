import type { EChartsOption, SeriesOption } from 'echarts';
import { getSourceColor } from '../metricRegistry';
import type { MetricSeries, SleepStage, SourceInfo } from '../types';
import {
  SLEEP_STAGE_META,
  formatMinutes,
  formatNum,
  toLocalDayKey,
  type MetricGroup,
} from './dashboardFormatters';

export type SleepBlock = {
  stage: SleepStage;
  rowIndex: number;
  startMs: number;
  endMs: number;
  durationMins: number;
};

export function splitSleepSessions(series: MetricSeries): MetricSeries[] {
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

export function computeSleepBlocks(series: MetricSeries): {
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

export function pickBestSleepSeries(series: MetricSeries[]): MetricSeries {
  return (
    series
      .map((s) => ({ s, computed: computeSleepBlocks(s) }))
      .sort((a, b) => b.computed.blocks.length - a.computed.blocks.length)[0]?.s ?? series[0]
  );
}

export type SleepNightSummary = {
  label: string;
  startMs: number;
  endMs: number;
  totals: Record<SleepStage, number>;
  asleepMins: number;
  totalBedMins: number;
  startClockHour: number;
  endClockHour: number;
};

export function toNoonShiftedHour(ms: number): number {
  const d = new Date(ms);
  const h = d.getHours() + d.getMinutes() / 60;
  return h < 12 ? h + 24 : h;
}

export function formatClockHourLabel(shiftedHour: number): string {
  const h = ((Math.floor(shiftedHour) % 24) + 24) % 24;
  return `${String(h).padStart(2, '0')}:00`;
}

export function extractSleepNightSummaries(sleepStageSeries: MetricSeries): SleepNightSummary[] {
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

export function buildSleepStagesStackedOption(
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
    ...(nights.length > 1
      ? {
        dataZoom: [
          {
            type: 'inside' as const,
            xAxisIndex: 0,
            filterMode: 'none' as const,
            zoomOnMouseWheel: 'ctrl',
            moveOnMouseMove: true,
            moveOnMouseWheel: false,
            minValueSpan: 1,
          },
        ],
      }
      : {}),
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
        return `<div style="min-width:190px">
          <div style="display:flex;justify-content:space-between;gap:12px;font-weight:600;margin-bottom:2px"><span>${night.label}</span><span>${fmt(night.startMs)}-${fmt(night.endMs)}</span></div>
          <div style="display:flex;justify-content:space-between;gap:12px;font-size:11px;opacity:0.75;margin-bottom:6px"><span>Asleep ${formatMinutes(night.asleepMins)}</span><span>In bed ${formatMinutes(night.totalBedMins)}</span></div>
          ${rows}
        </div>`;
      },
    },
    legend: {
      type: 'scroll',
      top: 0,
      right: 0,
      itemWidth: 10,
      itemHeight: 10,
      pageIconSize: 10,
      pageIconColor: axisColor,
      pageIconInactiveColor: splitLineColor,
      pageTextStyle: { color: axisColor, fontSize: 10 },
      textStyle: { color: axisColor, fontSize: 11 },
    },
    grid: { top: 28, right: 14, bottom: 26, left: 42 },
    xAxis: {
      type: 'category',
      data: nights.map((n) => n.label),
      axisLabel: { color: axisColor, fontSize: 11, hideOverlap: true },
      axisLine: { lineStyle: { color: splitLineColor } },
    },
    yAxis: {
      type: 'value',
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

export function buildSleepSingleNightDonutOption(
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

export type SleepStageSourceEntry = {
  sourceId: string;
  label: string;
  color: string;
  nights: SleepNightSummary[];
};

export function renderSingleNightScheduleView(entries: SleepStageSourceEntry[]) {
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
                  {night.label}
                </span>
              </span>
              <span className="tabular-nums text-[11px] text-muted-foreground">
                <strong className="text-foreground">
                  {fmtTime(night.startMs)} - {fmtTime(night.endMs)}
                </strong>{' '}
                ({formatMinutes(night.asleepMins)} asleep)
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

export function buildSleepScheduleOption(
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
    ...(labels.length > 1
      ? {
        dataZoom: [
          {
            type: 'inside' as const,
            xAxisIndex: 0,
            filterMode: 'none' as const,
            zoomOnMouseWheel: 'ctrl',
            moveOnMouseMove: true,
            moveOnMouseWheel: false,
            minValueSpan: 1,
          },
        ],
      }
      : {}),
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
          ? `<div style="font-weight:600;margin-bottom:4px"><span style="display:inline-block;width:8px;height:8px;border-radius:999px;background:${entry.color};margin-right:6px;"></span>${entry.label}, ${night.label}</div>`
          : `<div style="font-weight:600;margin-bottom:4px">${night.label}</div>`;
        return `<div>
          ${header}
          <div>Bedtime: <strong>${fmt(night.startMs)}</strong></div>
          <div>Wake time: <strong>${fmt(night.endMs)}</strong></div>
          <div style="margin-top:4px;font-size:11px;opacity:0.8">Asleep: ${formatMinutes(night.asleepMins)}, in bed: ${formatMinutes(night.totalBedMins)}</div>
        </div>`;
      },
    },
    legend: multi
      ? {
        type: 'scroll',
        top: 0,
        right: 0,
        itemWidth: 10,
        itemHeight: 10,
        pageIconSize: 10,
        pageIconColor: axisColor,
        pageIconInactiveColor: splitLineColor,
        pageTextStyle: { color: axisColor, fontSize: 10 },
        textStyle: { color: axisColor, fontSize: 11 },
      }
      : undefined,
    grid: { top: multi ? 28 : 16, right: 16, bottom: 26, left: 48 },
    xAxis: {
      type: 'category',
      data: labels,
      axisLabel: { color: axisColor, fontSize: 11, hideOverlap: true },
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
        clip: true,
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

export function aggregateSleepDurationByNight(points: MetricSeries['points']): {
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

export function buildSleepNightlyBarOption(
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
      ...(xLabels.length > 1
        ? {
          dataZoom: [
            {
              type: 'inside' as const,
              xAxisIndex: 0,
              filterMode: 'none' as const,
              zoomOnMouseWheel: 'ctrl',
              moveOnMouseMove: true,
              moveOnMouseWheel: false,
              minValueSpan: 1,
            },
          ],
        }
        : {}),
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
        echartsSeries.length >= 1
          ? {
            type: 'scroll',
            top: 0,
            right: 8,
            itemWidth: 10,
            itemHeight: 8,
            pageIconSize: 10,
            pageIconColor: axisColor,
            pageIconInactiveColor: splitLineColor,
            pageTextStyle: { color: axisColor, fontSize: 10 },
            textStyle: { color: axisColor, fontSize: 11 },
          }
          : undefined,
      grid: { top: echartsSeries.length >= 1 ? 30 : 14, right: 16, bottom: 26, left: 46 },
      xAxis: {
        type: 'category',
        data: xLabels,
        axisLabel: { color: axisColor, fontSize: 11, hideOverlap: true },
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
