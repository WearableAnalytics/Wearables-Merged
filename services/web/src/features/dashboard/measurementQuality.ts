import { getMetricConfig, type MetricConfig } from './metricRegistry.ts';
import type { DataPoint, MetricSeries } from './types';

export type TimeWindow = [number, number]; // [start, end), epoch milliseconds

// Use local calendar boundaries, including 23 and 25 hour days, like the date picker.
export function midnight(ms: number, offset = 0): number {
  const d = new Date(ms);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + offset).getTime();
}

export function previousFortnight(start: number): TimeWindow {
  return [midnight(start, -14), midnight(start)];
}

export function dayCount([start, end]: TimeWindow): number {
  const ordinal = (t: number) => {
    const d = new Date(t);
    return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86400000;
  };
  return ordinal(end - 1) - ordinal(start) + 1;
}

// JS Date truncates sub-millisecond offsets. Keep the remaining digits when
// checking interval boundaries so a small overlap cannot become adjacency.
function instant(iso?: string): bigint | undefined {
  const match = iso?.match(/^\d{4}-\d{2}-\d{2}T\d\d:\d\d:\d\d(?:\.(\d{1,9}))?(?:Z|[+-]\d\d:\d\d)$/);
  if (!match || !iso) return;
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return;
  return BigInt(ms) * 1000000n + BigInt((match[1] ?? '').padEnd(9, '0').slice(3));
}

function dailyTotals(series: MetricSeries, [from, to]: TimeWindow): MetricSeries {
  const reject = (issue: string) => ({ ...series, issue, points: [] });
  if (series.unidentified) return reject('Unknown source');
  if (!series.unit) return reject('Missing unit');
  const days = new Map<number, number>();
  const intervals = [];
  for (const point of series.points) {
    const start = instant(point.periodStart);
    const end = instant(point.periodEnd);
    if (start === undefined || end === undefined) return reject('Missing interval');
    if (end <= start || !Number.isFinite(point.value) || point.value < 0) return reject('Invalid interval or value');
    if (start < BigInt(from) * 1000000n || end > BigInt(to) * 1000000n) return reject('Interval crosses range');
    intervals.push({ start, end, value: point.value });
  }
  // The recorded timestamp can differ from the start of an interval.
  intervals.sort((a, b) => a.start < b.start ? -1 : a.start > b.start ? 1 : 0);
  let previousEnd: bigint | undefined;
  for (const { start, end, value } of intervals) {
    if (previousEnd !== undefined && start < previousEnd) return reject('Overlapping intervals');
    previousEnd = end;
    const day = midnight(Number(start / 1000000n));
    if (end > BigInt(midnight(day, 1)) * 1000000n) return reject('Interval crosses midnight');
    const total = (days.get(day) ?? 0) + value;
    if (!Number.isFinite(total)) return reject('Invalid total');
    days.set(day, total);
  }
  // Place the bar inside the displayed portion of its day, even for a partial day.
  const points = Array.from(days, ([day, value]) => {
    const left = Math.max(day, from);
    const right = Math.min(midnight(day, 1), to);
    return { ts: new Date(left + Math.floor((right - left) / 2)).toISOString(), value };
  });
  return { ...series, points };
}

function mean(values: number[]) {
  const sum = values.reduce((total, value) => total + value, 0);
  return Number.isFinite(sum) ? sum / values.length
    : values.reduce((total, value) => total + value / values.length, 0);
}

function byDay(points: DataPoint[]) {
  const days = new Map<number, number[]>();
  for (const { ts, value } of points) {
    const day = midnight(Date.parse(ts));
    if (!days.has(day)) days.set(day, []);
    days.get(day)!.push(value);
  }
  return days;
}

function prepare(series: MetricSeries, config: MetricConfig, window: TimeWindow) {
  const points = series.points.filter(p => {
    const ms = Date.parse(p.ts);
    return ms >= window[0] && ms < window[1];
  });
  const result = { ...series, points };
  const chart = series.issue ? { ...series, points: [] }
    : config.kpiMode === 'daily_sum' ? dailyTotals(result, window) : result;
  return { chart, count: points.length };
}

function baselineFor(
  series: MetricSeries, config: MetricConfig, window: TimeWindow, previous?: MetricSeries,
) {
  if (!previous || series.unidentified || previous.unidentified || previous.issue ||
      previous.sourceId !== series.sourceId || previous.metric !== series.metric ||
      !series.unit || previous.unit !== series.unit || config.chartKind === 'hypnogram' ||
      config.chartKind === 'blood_pressure') return;
  const history = prepare(previous, config, previousFortnight(window[0]));
  const days = byDay(history.chart.points);
  if (days.size !== 14) return;
  // Equal day weights. A heavily sampled day must not dominate the reference.
  return mean(Array.from(days.values(), values =>
    config.kpiMode === 'mean' ? mean(values) : values[values.length - 1],
  ));
}

export function summarizeSeries(series: MetricSeries, window: TimeWindow, previous?: MetricSeries) {
  const config = getMetricConfig(series.metric, series.label, series.unit);
  const { chart, count } = prepare(series, config, window);
  const days = byDay(chart.points);
  const latest = chart.points.at(-1);
  const daily = config.kpiMode === 'daily_sum';
  let min = Infinity;
  let max = -Infinity;
  for (const { value } of chart.points) {
    min = Math.min(min, value);
    max = Math.max(max, value);
  }
  const lastDay = latest ? midnight(Date.parse(latest.ts)) : undefined;
  const partial = daily && lastDay !== undefined &&
    (window[0] > lastDay || window[1] < midnight(lastDay, 1));
  const primaryValue = !series.unidentified && config.kpiMode === 'mean' && latest
    ? mean(Array.from(days.values(), mean)) : latest?.value;
  const baseline = latest ? baselineFor(series, config, window, previous) : undefined;
  const delta = baseline !== undefined && primaryValue !== undefined && !partial
    ? primaryValue - baseline : undefined;
  return {
    chart, primaryValue, secondaryLatest: latest?.valueSecondary, baseline, delta, partial, lastDay,
    min: latest ? min : undefined, max: latest ? max : undefined,
    count, days: days.size,
  };
}

export type SeriesSummary = ReturnType<typeof summarizeSeries>;

export function formatNum(value: number, decimals = 0): string {
  return value.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

// Subtract the numbers as displayed. Rounding just the difference can say
// "no change" next to two different displayed values, e.g. 60.6 and 60.4.
export function comparisonText(summary: SeriesSummary, decimals = 0) {
  if (summary.chart.unidentified) return 'Unknown source';
  if (!summary.chart.unit) return 'Missing unit';
  if (summary.partial) return 'Partial day · no comparison';
  if (summary.baseline === undefined || summary.primaryValue === undefined) return 'Insufficient history';
  const rounded = (n: number) => Number(formatNum(n, decimals).replaceAll(',', ''));
  const change = rounded(summary.primaryValue) - rounded(summary.baseline);
  if (!change) return 'No change at shown precision';
  return (change > 0 ? '+' : '') + formatNum(change, decimals) + ' vs. prior 14 days';
}
