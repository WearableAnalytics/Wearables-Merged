import type { EChartsOption, SeriesOption } from 'echarts';
import { getSourceColor } from '../metricRegistry';
import type { MetricSeries, SleepStage, SourceInfo } from '../types';
import {
  SLEEP_STAGE_META,
  combineSeriesPoints,
  formatDayKeyLabel,
  formatMinutes,
  formatNum,
  getWorkoutGlyph,
  insertGapsForLine,
  isMidnightSummaryPoint,
  toLocalDayKey,
  type MetricGroup,
  type WorkoutMarkerRange,
} from './dashboardFormatters';
import {
  aggregateSleepDurationByNight,
  computeSleepBlocks,
  pickBestSleepSeries,
} from './sleepCharts';

export function renderSingleReadingView(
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
                <span className="h-2.5 w-px bg-border" />
                <span className="text-[11px] text-muted-foreground">{row.tsLabel}</span>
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
                    <span className="h-2.5 w-px bg-border" />
                    <span
                      className={`font-medium ${inRef ? 'text-emerald-500' : 'text-amber-500'
                        }`}
                    >
                      {row.value < refBand[0] ? 'Below ref' : row.value > refBand[1] ? 'Above ref' : 'In ref'}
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

export function buildChartOption(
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
        axisLabel: { color: axisColor, fontSize: 11, hideOverlap: true },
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
          clip: true,
          renderItem: (params, api) => {
            const coordSys = params.coordSys as unknown as {
              x: number;
              y: number;
              width: number;
              height: number;
            };
            const rowIndex = api.value(0) as number;
            const nextRowIndex = api.value(4) as number;
            const start = api.coord([api.value(1), rowIndex]);
            const end = api.coord([api.value(2), rowIndex]);
            if (end[0] < coordSys.x || start[0] > coordSys.x + coordSys.width) {
              return null;
            }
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
    const primarySrc = sourceMap.get(primary.sourceId);
    const primaryLabel = primarySrc?.label ?? primary.sourceId;
    const primaryColor = getSourceColor(primary.sourceId, primarySrc?.color);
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
        type: 'scroll',
        top: 0,
        right: 8,
        itemWidth: 14,
        itemHeight: 8,
        pageIconSize: 10,
        pageIconColor: axisColor,
        pageIconInactiveColor: splitLineColor,
        pageTextStyle: { color: axisColor, fontSize: 10 },
        textStyle: { color: axisColor, fontSize: 11 },
      },
      grid: { top: 28, right: 16, bottom: 26, left: 42 },
      xAxis: {
        type: 'time',
        min: timeWindow[0],
        max: timeWindow[1],
        axisLabel: { color: axisColor, fontSize: 11, hideOverlap: true },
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
          name: `${primaryLabel} (Sys)`,
          type: 'line',
          smooth: 0.2,
          symbolSize: 5,
          itemStyle: { color: primaryColor },
          lineStyle: { width: 2, color: primaryColor },
          data: sysPts,
        },
        {
          name: `${primaryLabel} (Dia)`,
          type: 'line',
          smooth: 0.2,
          symbolSize: 5,
          itemStyle: { color: primaryColor, opacity: 0.65 },
          lineStyle: { width: 2, type: 'dashed', color: primaryColor, opacity: 0.7 },
          data: diaPts,
        },
      ],
    };
  }

  const useCompare = compareSources || series.length === 1;
  const echartsSeries: SeriesOption[] = [];
  const lineSeriesLookup: Array<{
    name: string;
    color: string;
    gappedPts: Array<[number, number | null]>;
    deviceByTs: Map<number, string>;
    showDeviceInTooltip: boolean;
  }> = [];

  if (useCompare) {
    for (const s of series) {
      const src = sourceMap.get(s.sourceId);
      const color = getSourceColor(s.sourceId, src?.color);
      const deviceByTs = new Map<number, string>();
      const distinctDevices = new Set<string>();
      const rawPts: Array<[number, number]> = s.points
        .map((pt): [number, number] => {
          const ms = new Date(pt.ts).getTime();
          if (pt.deviceHint && Number.isFinite(ms)) {
            deviceByTs.set(ms, pt.deviceHint);
            distinctDevices.add(pt.deviceHint);
          }
          return [ms, pt.value];
        })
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
        const seriesName = src?.label ?? s.sourceId;
        const gappedPts = insertGapsForLine(rawPts);
        const sourceOrigins = (src?.deviceHint ?? '')
          .split('\n')
          .map((l) => l.trim())
          .filter((l) => Boolean(l) && !/^via\s+/i.test(l))
          .flatMap((l) => l.split(',').map((part) => part.trim()).filter(Boolean));
        const showDeviceInTooltip = distinctDevices.size > 1 || sourceOrigins.length > 1;
        lineSeriesLookup.push({
          name: seriesName,
          color,
          gappedPts,
          deviceByTs,
          showDeviceInTooltip,
        });
        echartsSeries.push({
          name: seriesName,
          type: 'line',
          smooth: 0.25,
          connectNulls: false,
          showSymbol: rawPts.length <= 20,
          symbolSize: 5,
          itemStyle: { color },
          lineStyle: { width: 2, color },
          areaStyle: series.length === 1 ? { color, opacity: 0.08 } : undefined,
          data: gappedPts,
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
    const combinedData = config.chartKind === 'line' ? insertGapsForLine(combined) : combined;
    const primaryColor = isDark ? '#cbd5e1' : '#334155';
    echartsSeries.push({
      name: 'Combined',
      type: config.chartKind === 'bar' ? 'bar' : 'line',
      smooth: config.chartKind === 'line' ? 0.25 : undefined,
      connectNulls: false,
      barMaxWidth: 24,
      showSymbol: combined.length <= 20,
      itemStyle: {
        color: primaryColor,
        borderRadius: config.chartKind === 'bar' ? [4, 4, 0, 0] : undefined,
      },
      lineStyle: config.chartKind === 'line' ? { width: 2.2, color: primaryColor } : undefined,
      areaStyle: config.chartKind === 'line' ? { color: primaryColor, opacity: 0.09 } : undefined,
      data: combinedData,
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
    const badgeLanes: Array<Array<[number, number]>> = [];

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
        if (params.dataIndex === 0) badgeLanes.length = 0;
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

        // Draw sport symbol badge along the x-axis; stack overlapping parallel workouts into up to 3 lanes
        const usePill = width >= 60;
        const pillW = usePill ? Math.min(width, 96) : 16;
        const badgeHalfW = pillW / 2;
        const bLeft = centerX - badgeHalfW - 2;
        const bRight = centerX + badgeHalfW + 2;
        let lane = -1;
        for (let l = 0; l < 3; l += 1) {
          const occupied = badgeLanes[l] ?? [];
          const collides = occupied.some(([oL, oR]) => bLeft < oR && bRight > oL);
          if (!collides) {
            lane = l;
            if (!badgeLanes[l]) badgeLanes[l] = [];
            badgeLanes[l].push([bLeft, bRight]);
            break;
          }
        }
        if (lane >= 0) {
          const yOffset = lane * 19;
          if (usePill) {
            children.push(
              {
                type: 'rect',
                shape: {
                  x: centerX - pillW / 2,
                  y: bottomY - 21 - yOffset,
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
                  y: bottomY - 13.5 - yOffset,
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
                  cy: bottomY - 13 - yOffset,
                  r: 8,
                },
                style: { fill: badgeBg, stroke: badgeBorder, lineWidth: 1 },
              },
              {
                type: 'text',
                style: {
                  text: glyph,
                  x: centerX,
                  y: bottomY - 12.5 - yOffset,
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
        config.chartKind === 'line'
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
            const formatReading = (rawVal: number): string => {
              if (config.unit === 'min' && rawVal >= 60) {
                return formatMinutes(rawVal);
              }
              const dec = config.decimals ?? 1;
              const unit = config.unit ? ` ${config.unit}` : '';
              return `${formatNum(rawVal, dec)}${unit}`;
            };
            const seriesByName = new Map(lineSeriesLookup.map((e) => [e.name, e]));
            const formatMetaSuffix = (deviceLabel?: string, timeLabel?: string): string => {
              const parts = [deviceLabel, timeLabel].filter(Boolean);
              if (parts.length === 0) return '';
              return ` <span style="opacity:0.6;font-size:10px">(${parts.join(', ')})</span>`;
            };
            const presentNames = new Set<string>();
            const rows: string[] = [];
            for (const it of dataItems) {
              const rawVal = Array.isArray(it.value) ? it.value[1] : it.value;
              if (typeof rawVal !== 'number' || !Number.isFinite(rawVal)) continue;
              if (it.seriesName) presentNames.add(it.seriesName);
              const pointTs = Array.isArray(it.value) ? it.value[0] : tsMs;
              const lookupEntry = it.seriesName ? seriesByName.get(it.seriesName) : undefined;
              const devLabel =
                lookupEntry?.showDeviceInTooltip && Number.isFinite(pointTs)
                  ? lookupEntry.deviceByTs.get(pointTs)
                  : undefined;
              rows.push(
                `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px"><span>${it.marker ?? ''}${it.seriesName ?? ''}${formatMetaSuffix(devLabel)}</span><strong>${formatReading(rawVal)}</strong></div>`,
              );
            }
            // Include other providers whose drawn line spans the hovered timestamp 
            if (Number.isFinite(tsMs) && lineSeriesLookup.length > 1) {
              for (const entry of lineSeriesLookup) {
                const pts = entry.gappedPts;
                if (presentNames.has(entry.name) || pts.length === 0) continue;
                if (tsMs < pts[0][0] || tsMs > pts[pts.length - 1][0]) continue;
                let lo = 0;
                let hi = pts.length - 1;
                while (lo < hi) {
                  const mid = (lo + hi) >> 1;
                  if (pts[mid][0] < tsMs) lo = mid + 1;
                  else hi = mid;
                }
                const right = pts[lo];
                let picked: [number, number] | null = null;
                if (right[0] === tsMs && right[1] !== null) {
                  picked = [right[0], right[1]];
                } else if (lo > 0) {
                  const left = pts[lo - 1];
                  // Only match when left and right are connected by a real line segment
                  if (left[1] !== null && right[1] !== null) {
                    const useLeft = Math.abs(tsMs - left[0]) <= Math.abs(right[0] - tsMs);
                    picked = useLeft ? [left[0], left[1]] : [right[0], right[1]];
                  }
                }
                if (picked) {
                  const dot = `<span style="display:inline-block;margin-right:4px;border-radius:10px;width:10px;height:10px;background-color:${entry.color};"></span>`;
                  let timeHint: string | undefined;
                  if (Math.abs(picked[0] - tsMs) >= 60_000) {
                    const pDt = new Date(picked[0]);
                    const hDt = new Date(tsMs);
                    const sameDay =
                      pDt.getFullYear() === hDt.getFullYear() &&
                      pDt.getMonth() === hDt.getMonth() &&
                      pDt.getDate() === hDt.getDate();
                    timeHint = sameDay
                      ? pDt.toLocaleTimeString('en-GB', {
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      })
                      : pDt.toLocaleDateString('en-GB', {
                        day: '2-digit',
                        month: 'short',
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      });
                  }
                  const devLabel = entry.showDeviceInTooltip
                    ? entry.deviceByTs.get(picked[0])
                    : undefined;
                  rows.push(
                    `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px"><span>${dot}${entry.name}${formatMetaSuffix(devLabel, timeHint)}</span><strong>${formatReading(picked[1])}</strong></div>`,
                  );
                }
              }
            }
            const activeWorkouts = Number.isFinite(tsMs)
              ? relevantWorkouts
                .filter(({ marker: w }) => tsMs >= w.startMs && tsMs <= w.endMs)
                .map(({ marker: w }) => w)
              : [];
            const workoutFooter = activeWorkouts.length > 0
              ? (() => {
                const fmtT = (ms: number) =>
                  new Date(ms).toLocaleTimeString('en-GB', {
                    hour: '2-digit',
                    minute: '2-digit',
                    hour12: false,
                  });
                const entries = activeWorkouts.map((w) => {
                  const durMins = Math.max(1, (w.endMs - w.startMs) / 60_000);
                  const srcText =
                    w.sources.length > 0
                      ? `<div style="opacity:0.75">${w.sources.join(', ')}</div>`
                      : '';
                  return `<div style="margin-bottom:3px">${getWorkoutGlyph(w.label)} <strong>${w.label}</strong>, ${fmtT(w.startMs)}-${fmtT(w.endMs)} (${formatMinutes(durMins)})${srcText}</div>`;
                });
                return `<div style="margin-top:6px;padding-top:5px;border-top:1px solid ${tooltipBorder};color:${isDark ? '#38bdf8' : '#0284c7'};font-size:11px">${entries.join('')}<div style="opacity:0.75;font-size:10px">Click marker to open in Activity</div></div>`;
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
      echartsSeries.filter((s) => s.name !== '__workout_markers__').length >= 1
        ? {
          type: 'scroll',
          top: 0,
          right: 8,
          itemWidth: 12,
          itemHeight: 8,
          pageIconSize: 10,
          pageIconColor: axisColor,
          pageIconInactiveColor: splitLineColor,
          pageTextStyle: { color: axisColor, fontSize: 10 },
          textStyle: { color: axisColor, fontSize: 11 },
          data: echartsSeries
            .map((s) => s.name)
            .filter((n): n is string => typeof n === 'string' && n !== '__workout_markers__'),
        }
        : undefined,
    grid: {
      top: echartsSeries.filter((s) => s.name !== '__workout_markers__').length >= 1 ? 28 : 14,
      right: 16,
      bottom: 26,
      left: 44,
    },
    xAxis: {
      type: 'time',
      min: timeWindow[0],
      max: timeWindow[1],
      axisLabel: { color: axisColor, fontSize: 11, hideOverlap: true },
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

export type DayCumulativeAggregation = {
  total: number;
  isDailySummaryOnly: boolean;
  excludeMidnightFromHourly: boolean;
};

export function aggregateCumulativeDay(points: MetricSeries['points'][number][]): DayCumulativeAggregation {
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

export type CumulativeChartResult = {
  option: EChartsOption;
  effectiveMode: 'daily' | 'hourly';
  hasAnyIntraday: boolean;
  dailyOnlyBadges: Array<{ sourceId: string; label: string; color: string; total: number }>;
};

export function buildCumulativeBarOption(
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
        itemStyle: { color: isDark ? '#cbd5e1' : '#334155', borderRadius: [4, 4, 0, 0] },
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
            typeof val === 'number'
              ? `${formatNum(val, decimals)}${config.unit ? ` ${config.unit}` : ''}`
              : '—',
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
        grid: { top: echartsSeries.length >= 1 ? 30 : 14, right: 16, bottom: 26, left: 48 },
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
      itemStyle: { color: isDark ? '#cbd5e1' : '#334155', borderRadius: [4, 4, 0, 0] },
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
          typeof val === 'number'
            ? `${formatNum(val, decimals)}${config.unit ? ` ${config.unit}` : ''}`
            : '—',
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
      grid: { top: echartsSeries.length >= 1 ? 30 : 14, right: 16, bottom: 26, left: 52 },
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

export function summarizeGroup(group: MetricGroup) {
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
