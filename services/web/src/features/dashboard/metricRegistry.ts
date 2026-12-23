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
  ageAdjustedReference?: boolean;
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
  HRV_RMSSD: {
    metric: 'HRV_RMSSD',
    label: 'Heart Rate Variability (RMSSD)',
    shortLabel: 'HRV (RMSSD)',
    unit: 'ms',
    category: 'vitals',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'mean',
    higherIsBetter: true,
    order: 20,
    decimals: 0,
  },
  HRV_SDNN: {
    metric: 'HRV_SDNN',
    label: 'Heart Rate Variability (SDNN)',
    shortLabel: 'HRV (SDNN)',
    unit: 'ms',
    category: 'vitals',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'mean',
    higherIsBetter: true,
    order: 21,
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
  RECOVERY_SCORE: {
    metric: 'RECOVERY_SCORE',
    label: 'Recovery Score',
    shortLabel: 'Recovery',
    unit: 'score',
    category: 'vitals',
    chartKind: 'line',
    showKpi: false,
    kpiMode: 'latest',
    higherIsBetter: true,
    order: 45,
    decimals: 0,
  },
  STRESS_LEVEL: {
    metric: 'STRESS_LEVEL',
    label: 'Stress Level',
    shortLabel: 'Stress',
    unit: 'score',
    category: 'vitals',
    chartKind: 'line',
    showKpi: false,
    kpiMode: 'mean',
    higherIsBetter: false,
    order: 46,
    decimals: 0,
  },
  RESTING_HEART_RATE: {
    metric: 'RESTING_HEART_RATE',
    label: 'Resting Heart Rate',
    shortLabel: 'Resting HR',
    unit: 'bpm',
    category: 'vitals',
    chartKind: 'line',
    showKpi: true,
    kpiMode: 'latest',
    referenceBand: [48, 80],
    order: 15,
    decimals: 0,
  },
  WALKING_HEART_RATE_AVERAGE: {
    metric: 'WALKING_HEART_RATE_AVERAGE',
    label: 'Walking Heart Rate Avg',
    shortLabel: 'Walking HR',
    unit: 'bpm',
    category: 'vitals',
    chartKind: 'line',
    showKpi: false,
    kpiMode: 'mean',
    order: 18,
    decimals: 0,
  },
  SLEEP_STAGE: {
    metric: 'SLEEP_STAGE',
    label: 'Sleep Stages',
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
  SLEEP_ASLEEP: {
    metric: 'SLEEP_ASLEEP',
    label: 'Sleep Asleep',
    shortLabel: 'Sleep',
    unit: 'min',
    category: 'sleep',
    chartKind: 'bar',
    showKpi: true,
    kpiMode: 'latest',
    higherIsBetter: true,
    order: 56,
    decimals: 0,
  },
  SLEEP_ASLEEP_CORE: {
    metric: 'SLEEP_ASLEEP_CORE',
    label: 'Sleep Core / Light',
    shortLabel: 'Light Sleep',
    unit: 'min',
    category: 'sleep',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'latest',
    order: 57,
    decimals: 0,
  },
  SLEEP_DEEP: {
    metric: 'SLEEP_DEEP',
    label: 'Deep Sleep',
    shortLabel: 'Deep Sleep',
    unit: 'min',
    category: 'sleep',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'latest',
    higherIsBetter: true,
    order: 58,
    decimals: 0,
  },
  SLEEP_REM: {
    metric: 'SLEEP_REM',
    label: 'REM Sleep',
    shortLabel: 'REM Sleep',
    unit: 'min',
    category: 'sleep',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'latest',
    higherIsBetter: true,
    order: 59,
    decimals: 0,
  },
  SLEEP_AWAKE: {
    metric: 'SLEEP_AWAKE',
    label: 'Sleep Awake',
    shortLabel: 'Awake',
    unit: 'min',
    category: 'sleep',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'latest',
    order: 59.5,
    decimals: 0,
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
    shortLabel: 'Active Energy',
    unit: 'kcal',
    category: 'activity',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'daily_sum',
    order: 70,
    decimals: 0,
  },
  WORKOUT: {
    metric: 'WORKOUT',
    label: 'Workouts & Activities',
    shortLabel: 'Workouts',
    unit: 'min',
    category: 'activity',
    chartKind: 'workout_timeline',
    showKpi: false,
    kpiMode: 'daily_sum',
    higherIsBetter: true,
    order: 71,
    decimals: 0,
  },
  BASAL_ENERGY_BURNED: {
    metric: 'BASAL_ENERGY_BURNED',
    label: 'Basal Energy Burned',
    shortLabel: 'Basal Energy',
    unit: 'kcal',
    category: 'activity',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'daily_sum',
    order: 72,
    decimals: 0,
  },
  EXERCISE_MINUTES: {
    metric: 'EXERCISE_MINUTES',
    label: 'Exercise Minutes',
    shortLabel: 'Exercise',
    unit: 'min',
    category: 'activity',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'daily_sum',
    higherIsBetter: true,
    order: 73,
    decimals: 0,
  },
  DISTANCE_WALKING_RUNNING: {
    metric: 'DISTANCE_WALKING_RUNNING',
    label: 'Walking & Running Distance',
    shortLabel: 'Distance',
    unit: 'm',
    category: 'activity',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'daily_sum',
    higherIsBetter: true,
    order: 74,
    decimals: 0,
  },
  FLIGHTS_CLIMBED: {
    metric: 'FLIGHTS_CLIMBED',
    label: 'Flights Climbed',
    shortLabel: 'Flights',
    unit: 'flights',
    category: 'activity',
    chartKind: 'bar',
    showKpi: false,
    kpiMode: 'daily_sum',
    higherIsBetter: true,
    order: 76,
    decimals: 0,
  },
  VO2_MAX: {
    metric: 'VO2_MAX',
    label: 'VO₂ Max',
    shortLabel: 'VO₂ Max',
    unit: 'mL/kg/min',
    category: 'activity',
    chartKind: 'line',
    showKpi: false,
    kpiMode: 'latest',
    higherIsBetter: true,
    order: 78,
    decimals: 1,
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

function inferFallbackCategory(key: string): MetricCategory {
  if (key.startsWith('SLEEP_') || key.includes('_SLEEP')) return 'sleep';
  if (
    key.includes('HEART_RATE') ||
    key.includes('HRV') ||
    key.includes('SPO2') ||
    key.includes('OXYGEN') ||
    key.includes('BLOOD_PRESSURE') ||
    key.includes('RESPIRAT')
  ) {
    return 'vitals';
  }
  if (
    key.includes('STEP') ||
    key.includes('CALORIE') ||
    key.includes('ENERGY') ||
    key.includes('DISTANCE') ||
    key.includes('FLIGHT') ||
    key.includes('WORKOUT') ||
    key.includes('EXERCISE')
  ) {
    return 'activity';
  }
  if (
    key.includes('WEIGHT') ||
    key.includes('BMI') ||
    key.includes('BODY_') ||
    key.includes('TEMP')
  ) {
    return 'body';
  }
  return 'other';
}

export function getAgeAdjustedReferenceBand(
  metricKey: string,
  ageYears?: number | null,
  fallback?: [number, number],
): { band?: [number, number]; ageAdjusted: boolean } {
  if (typeof ageYears !== 'number' || !Number.isFinite(ageYears) || ageYears < 0) {
    return { band: fallback, ageAdjusted: false };
  }

  switch (metricKey) {
    case 'SLEEP_DURATION': {
      const band: [number, number] =
        ageYears < 6
          ? [10, 13]
          : ageYears <= 13
            ? [9, 11]
            : ageYears <= 17
              ? [8, 10]
              : ageYears <= 64
                ? [7, 9]
                : [7, 8];
      return { band, ageAdjusted: true };
    }
    case 'HRV_RMSSD':
    case 'HRV_SDNN': {
      const band: [number, number] =
        ageYears < 25
          ? [45, 110]
          : ageYears < 35
            ? [40, 100]
            : ageYears < 45
              ? [32, 85]
              : ageYears < 55
                ? [25, 75]
                : ageYears < 65
                  ? [20, 60]
                  : [15, 45];
      return { band, ageAdjusted: true };
    }
    case 'HEART_RATE': {
      const band: [number, number] =
        ageYears < 6
          ? [80, 130]
          : ageYears <= 12
            ? [70, 115]
            : ageYears <= 17
              ? [60, 105]
              : [50, 95];
      return { band, ageAdjusted: true };
    }
    case 'RESTING_HEART_RATE': {
      const band: [number, number] =
        ageYears < 6
          ? [75, 115]
          : ageYears <= 12
            ? [65, 105]
            : ageYears <= 17
              ? [55, 95]
              : [50, 85];
      return { band, ageAdjusted: true };
    }
    case 'RESPIRATION_RATE': {
      const band: [number, number] =
        ageYears < 6
          ? [20, 32]
          : ageYears <= 12
            ? [18, 28]
            : ageYears <= 17
              ? [14, 22]
              : [12, 20];
      return { band, ageAdjusted: true };
    }
    default:
      return { band: fallback, ageAdjusted: false };
  }
}

/**
 * Resolves metadata for any metric
 */
export function getMetricConfig(
  metric: string,
  fallbackLabel?: string,
  fallbackUnit?: string,
  ageYears?: number | null,
): MetricConfig {
  const key = metric.trim().toUpperCase();
  const known = REGISTRY[key];
  if (known) {
    const ref = getAgeAdjustedReferenceBand(key, ageYears, known.referenceBand);
    return {
      ...known,
      label: fallbackLabel || known.label,
      unit: known.unit || (fallbackUnit && fallbackUnit !== '1' ? fallbackUnit : ''),
      referenceBand: ref.band,
      ageAdjustedReference: ref.ageAdjusted,
    };
  }
  const label = fallbackLabel || humanizeMetricKey(key);
  const category = inferFallbackCategory(key);
  const isCumulativeFallback =
    key.includes('STEP') ||
    key.includes('CALORIE') ||
    key.includes('ENERGY') ||
    key.includes('DISTANCE') ||
    key.includes('FLIGHT') ||
    key.includes('FLOOR');
  return {
    metric: key,
    label,
    shortLabel: label,
    unit: fallbackUnit && fallbackUnit !== '1' ? fallbackUnit : '',
    category,
    chartKind: category === 'activity' || category === 'sleep' ? 'bar' : 'line',
    showKpi: true,
    kpiMode: isCumulativeFallback ? 'daily_sum' : 'latest',
    order: 200,
    decimals: isCumulativeFallback ? 0 : 1,
  };
}

const KNOWN_SOURCE_COLORS: Record<string, string> = {
  garmin: '#0A66C2',
  oura: '#7C3AED',
  polar: '#DC2626',
  google_health: '#F59E0B',
  fitbit: '#F59E0B',
  whoop: '#EA580C',
  withings: '#0891B2',
  apple_health: '#DB2777',
  health_connect: '#10B981',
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
