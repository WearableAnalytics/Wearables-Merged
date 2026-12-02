import type { ChartKind, MetricCategory } from './types';

export type MetricConfig = {
  metric: string;
  label: string;
  shortLabel: string;
  unit: string;
  category: MetricCategory;
  chartKind: ChartKind;

  showKpi: boolean; // Whether to show a top KPI card when data exists
  kpiMode: 'latest' | 'mean' | 'daily_sum'; // KPI aggregation mode
  higherIsBetter?: boolean; // Higher value is better
  referenceBand?: [number, number]; // Reference band
  order: number; // Prio
  decimals?: number;
};

const REGISTRY: Record<string, MetricConfig> = {
  HEART_RATE: {
    metric: 'HEART_RATE',
    label: 'Heart Rate',
    shortLabel: 'Heart Rate',
    unit: 'bpm',
    category: 'vitals',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'mean',
    referenceBand: [50, 95],
    order: 10,
    decimals: 0,
  },
  HRV: {
    metric: 'HRV',
    label: 'Heart Rate Variability (RMSSD)',
    shortLabel: 'HRV',
    unit: 'ms',
    category: 'vitals',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'mean',
    higherIsBetter: true,
    order: 20,
    decimals: 0,
  },
  SPO2: {
    metric: 'SPO2',
    label: 'Blood Oxygen (SpO₂)',
    shortLabel: 'SpO₂',
    unit: '%',
    category: 'vitals',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'mean',
    higherIsBetter: true,
    referenceBand: [95, 100],
    order: 30,
    decimals: 1,
  },
  BLOOD_PRESSURE: {
    metric: 'BLOOD_PRESSURE',
    label: 'Blood Pressure (Sys/Dia)',
    shortLabel: 'Blood Pressure',
    unit: 'mmHg',
    category: 'vitals',
    chartKind: 'blood_pressure',
    showKpi: true,
    kpiMode: 'latest',
    referenceBand: [60, 120],
    order: 35,
    decimals: 0,
  },
  RESPIRATION: {
    metric: 'RESPIRATION',
    label: 'Respiration Rate',
    shortLabel: 'Respiration',
    unit: 'brpm',
    category: 'vitals',
    chartKind: 'line',
    showKpi: false,
    kpiMode: 'mean',
    referenceBand: [12, 20],
    order: 40,
    decimals: 1,
  },
  SLEEP_STAGE: {
    metric: 'SLEEP_STAGE',
    label: 'Sleep Stages (Latest Night)',
    shortLabel: 'Sleep Stages',
    unit: '',
    category: 'sleep',
    chartKind: 'hypnogram',
    showKpi: false,
    kpiMode: 'latest',
    order: 50,
    decimals: 0,
  },
  SLEEP_DURATION: {
    metric: 'SLEEP_DURATION',
    label: 'Sleep Duration',
    shortLabel: 'Sleep',
    unit: 'h',
    category: 'sleep',
    chartKind: 'bar',
    showKpi: true,
    kpiMode: 'mean',
    higherIsBetter: true,
    referenceBand: [7, 9],
    order: 55,
    decimals: 1,
  },
  STEPS: {
    metric: 'STEPS',
    label: 'Daily Steps',
    shortLabel: 'Steps',
    unit: 'steps',
    category: 'activity',
    chartKind: 'bar',
    showKpi: true,
    kpiMode: 'daily_sum',
    higherIsBetter: true,
    order: 60,
    decimals: 0,
  },
  CALORIES: {
    metric: 'CALORIES',
    label: 'Active Calories',
    shortLabel: 'Calories',
    unit: 'kcal',
    category: 'activity',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'daily_sum',
    order: 70,
    decimals: 0,
  },
  BODY_WEIGHT: {
    metric: 'BODY_WEIGHT',
    label: 'Body Weight',
    shortLabel: 'Weight',
    unit: 'kg',
    category: 'body',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'latest',
    order: 80,
    decimals: 1,
  },
  SKIN_TEMPERATURE: {
    metric: 'SKIN_TEMPERATURE',
    label: 'Skin Temperature Deviation',
    shortLabel: 'Skin Temp',
    unit: '°C',
    category: 'body',
    chartKind: 'line',
    showKpi: false,
    kpiMode: 'latest',
    referenceBand: [-0.5, 0.5],
    order: 85,
    decimals: 2,
  },
};

export const CATEGORY_LABELS: Record<MetricCategory, string> = {
  vitals: 'Vitals',
  sleep: 'Sleep',
  activity: 'Activity',
  body: 'Body',
  other: 'Other',
};

export const CATEGORY_ORDER: MetricCategory[] = ['vitals', 'sleep', 'activity', 'body', 'other'];

function humanizeMetricKey(key: string): string {
  return key
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

/**
 * Resolves metadata for any metric
 */
export function getMetricConfig(
  metric: string,
  fallbackLabel?: string,
  fallbackUnit?: string,
): MetricConfig {
  const key = metric.trim().toUpperCase();
  const known = REGISTRY[key];
  if (known) {
    return {
      ...known,
      label: fallbackLabel || known.label,
      unit: fallbackUnit ?? known.unit,
    };
  }
  const label = fallbackLabel || humanizeMetricKey(key);
  return {
    metric: key,
    label,
    shortLabel: label,
    unit: fallbackUnit ?? '',
    category: 'other',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'latest',
    order: 200,
    decimals: 1,
  };
}

const KNOWN_SOURCE_COLORS: Record<string, string> = {
  garmin: '#0A66C2',
  oura: '#7C3AED',
  polar: '#DC2626',
  google_health: '#0F9D58',
  fitbit: '#0F9D58',
  whoop: '#EA580C',
  withings: '#0891B2',
  apple_health: '#DB2777',
  health_connect: '#2563EB',
  samsung: '#1D4ED8',
};

const FALLBACK_PALETTE = [
  '#0A66C2',
  '#7C3AED',
  '#0891B2',
  '#0F9D58',
  '#EA580C',
  '#DB2777',
  '#CA8A04',
];

export function getSourceColor(sourceId: string, explicitColor?: string): string {
  if (explicitColor) return explicitColor;
  const key = sourceId.trim().toLowerCase();
  if (KNOWN_SOURCE_COLORS[key]) return KNOWN_SOURCE_COLORS[key];
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  return FALLBACK_PALETTE[hash % FALLBACK_PALETTE.length];
}
