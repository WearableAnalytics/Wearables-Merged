import { getMetricConfig } from './metricRegistry.ts';
import { midnight } from './measurementQuality.ts';
import type { DashboardPayload, DataPoint, MetricSeries, SleepStage, SourceInfo } from './types';

export type SimulatorScenarioId = 'multi' | 'garmin_only' | 'polar_apple' | 'withings_home';

export type SimulatorScenario = {
  id: SimulatorScenarioId;
  label: string;
  description: string;
};

export const SIMULATOR_SCENARIOS: SimulatorScenario[] = [
  {
    id: 'multi',
    label: 'Multi-Provider (Garmin + Oura + Withings)',
    description: 'Overlapping HR/HRV/Sleep + exclusive Weight & Blood Pressure + a 6h data gap',
  },
  {
    id: 'garmin_only',
    label: 'Single Device (Garmin Watch + Custom Metric)',
    description: 'Single source auto-hides filter chips; demonstrates automatic fallback for VO2_MAX',
  },
  {
    id: 'polar_apple',
    label: 'Polar + Apple Health',
    description: 'Bluetooth band combined with phone health sync & skin temperature',
  },
  {
    id: 'withings_home',
    label: 'Withings Scale & BP Monitor',
    description: 'Only Body & Vitals metrics; Sleep & Activity tabs hide automatically',
  },
];

function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 0xffffffff;
  };
}

function buildHourlySeries(
  nowMs: number,
  rangeDays: number,
  stepHours: number,
  rand: () => number,
  fn: (hoursAgo: number, hourOfDay: number, noise: number) => number | null,
): DataPoint[] {
  const totalHours = rangeDays * 24;
  const points: DataPoint[] = [];
  for (let h = totalHours; h > 0; h -= stepHours) {
    const dt = new Date(nowMs - h * 3600_000);
    const val = fn(h, dt.getUTCHours(), (rand() - 0.5) * 2);
    if (val !== null) {
      points.push({ ts: dt.toISOString(), value: Number(val.toFixed(2)) });
    }
  }
  return points;
}

function buildDailySeries(
  nowMs: number,
  rangeDays: number,
  rand: () => number,
  fn: (daysAgo: number, noise: number) => number,
): DataPoint[] {
  const points: DataPoint[] = [];
  for (let d = rangeDays - 1; d >= 0; d -= 1) {
    const dt = new Date(midnight(nowMs - 1, -d));
    dt.setHours(12);
    if (dt.getTime() >= nowMs) dt.setTime(nowMs - 1);
    points.push({
      ts: dt.toISOString(),
      value: Number(fn(d, (rand() - 0.5) * 2).toFixed(2)),
    });
  }
  return points;
}

function buildLatestNightHypnogram(nowMs: number, offsetMinutes: number): DataPoint[] {
  const nightStart = new Date(nowMs);
  nightStart.setUTCHours(23, 0, 0, 0);
  if (nightStart.getTime() > nowMs - 8 * 3600_000) {
    nightStart.setTime(nightStart.getTime() - 86400_000);
  }
  const baseMs = nightStart.getTime() + offsetMinutes * 60_000;
  const pattern: Array<{ mins: number; stage: SleepStage }> = [
    { mins: 0, stage: 'awake' },
    { mins: 15, stage: 'light' },
    { mins: 45, stage: 'deep' },
    { mins: 105, stage: 'light' },
    { mins: 135, stage: 'rem' },
    { mins: 170, stage: 'light' },
    { mins: 200, stage: 'deep' },
    { mins: 245, stage: 'light' },
    { mins: 265, stage: 'awake' },
    { mins: 275, stage: 'light' },
    { mins: 310, stage: 'rem' },
    { mins: 355, stage: 'light' },
    { mins: 395, stage: 'rem' },
    { mins: 430, stage: 'light' },
    { mins: 455, stage: 'awake' },
  ];
  const stageNum: Record<SleepStage, number> = { deep: 1, light: 2, rem: 3, awake: 4 };
  return pattern.map((entry) => ({
    ts: new Date(baseMs + entry.mins * 60_000).toISOString(),
    value: stageNum[entry.stage],
    stage: entry.stage,
  }));
}

export function generateSimulatedDashboard(
  scenarioId: SimulatorScenarioId,
  rangeDays: number,
  nowMs = Date.now(),
): DashboardPayload {
  const stepHours = rangeDays <= 1 ? 0.5 : rangeDays <= 7 ? 2 : 6;
  const rand = seededRandom(scenarioId.length * 997 + rangeDays * 31);

  const sources: Omit<SourceInfo, 'lastReadingAt'>[] = [];
  const series: MetricSeries[] = [];

  if (scenarioId === 'multi') {
    sources.push(
      {
        id: 'garmin',
        label: 'Garmin Connect',
        deviceHint: 'Forerunner 265',
      },
      {
        id: 'oura',
        label: 'Oura Ring',
        deviceHint: 'Gen 4',
      },
      {
        id: 'withings',
        label: 'Withings',
        deviceHint: 'Body Scan & BPM',
      },
    );

    // Garmin HR (with an intentional 6h gap)
    series.push({
      metric: 'HEART_RATE',
      sourceId: 'garmin',
      points: buildHourlySeries(nowMs, rangeDays, stepHours, rand, (h, hour, n) => {
        if (h >= 12 && h <= 18) return null; // simulated charging/outage gap
        const circadian = hour >= 0 && hour < 6 ? -11 : hour >= 16 && hour <= 18 ? 16 : 2;
        return Math.max(46, 65 + circadian + n * 5);
      }),
    });
    // Oura HR
    series.push({
      metric: 'HEART_RATE',
      sourceId: 'oura',
      points: buildHourlySeries(nowMs, rangeDays, stepHours, rand, (_h, hour, n) => {
        const circadian = hour >= 0 && hour < 6 ? -12 : hour >= 16 && hour <= 18 ? 11 : 1;
        return Math.max(45, 63 + circadian + n * 3.5);
      }),
    });

    // HRV from both Garmin & Oura
    series.push({
      metric: 'HRV',
      sourceId: 'garmin',
      points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 56 - d * 0.15 + n * 7),
    });
    series.push({
      metric: 'HRV',
      sourceId: 'oura',
      points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 60 - d * 0.1 + n * 6),
    });

    // SpO2 from Garmin
    series.push({
      metric: 'SPO2',
      sourceId: 'garmin',
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.min(100, 97.5 + n * 1.1)),
    });

    // Blood Pressure exclusively from Withings
    series.push({
      metric: 'BLOOD_PRESSURE',
      sourceId: 'withings',
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 122 + n * 6).map((pt) => ({
        ...pt,
        valueSecondary: Number((77 + (rand() - 0.5) * 8).toFixed(0)),
      })),
    });

    // Sleep stages (Oura)
    series.push({
      metric: 'SLEEP_STAGE',
      sourceId: 'oura',
      points: buildLatestNightHypnogram(nowMs, 0),
    });
    series.push({
      metric: 'SLEEP_DURATION',
      sourceId: 'oura',
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.max(5.2, 7.5 + n * 0.9)),
    });
    series.push({
      metric: 'SLEEP_DURATION',
      sourceId: 'garmin',
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.max(5.0, 7.2 + n * 0.9)),
    });

    // Steps from Garmin
    series.push({
      metric: 'STEPS',
      sourceId: 'garmin',
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) =>
        Math.max(1800, Math.round(8100 + n * 3100)),
      ),
    });

    // Body weight from Withings
    series.push({
      metric: 'BODY_WEIGHT',
      sourceId: 'withings',
      points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 74.2 + d * 0.03 + n * 0.35),
    });
  } else if (scenarioId === 'garmin_only') {
    sources.push({
      id: 'garmin',
      label: 'Garmin Connect',
      deviceHint: 'Venu 3',
    });

    series.push(
      {
        metric: 'HEART_RATE',
        sourceId: 'garmin',
        points: buildHourlySeries(nowMs, rangeDays, stepHours, rand, (_h, hour, n) => {
          const circadian = hour < 6 ? -10 : hour >= 17 && hour <= 19 ? 18 : 2;
          return Math.max(48, 67 + circadian + n * 5);
        }),
      },
      {
        metric: 'HRV',
        sourceId: 'garmin',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 51 + n * 6),
      },
      {
        metric: 'SLEEP_STAGE',
        sourceId: 'garmin',
        points: buildLatestNightHypnogram(nowMs, 15),
      },
      {
        metric: 'SLEEP_DURATION',
        sourceId: 'garmin',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 7.0 + n * 0.8),
      },
      {
        metric: 'STEPS',
        sourceId: 'garmin',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.round(8900 + n * 2800)),
      },
      // Unknown/custom metric
      {
        metric: 'VO2_MAX',
        label: 'VO₂ Max Estimate',
        unit: 'mL/kg/min',
        sourceId: 'garmin',
        points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 44.8 - d * 0.04 + n * 0.3),
      },
    );
  } else if (scenarioId === 'polar_apple') {
    sources.push(
      {
        id: 'polar',
        label: 'Polar 360',
        deviceHint: 'Bluetooth',
      },
      {
        id: 'apple_health',
        label: 'Apple Health',
        deviceHint: 'iPhone 16',
      },
    );

    series.push(
      {
        metric: 'HEART_RATE',
        sourceId: 'polar',
        points: buildHourlySeries(nowMs, rangeDays, stepHours, rand, (_h, hour, n) => {
          const circadian = hour < 6 ? -10 : hour >= 12 && hour <= 14 ? 10 : 1;
          return Math.max(46, 62 + circadian + n * 4);
        }),
      },
      {
        metric: 'HRV',
        sourceId: 'polar',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 63 + n * 7),
      },
      {
        metric: 'SKIN_TEMPERATURE_DEVIATION',
        sourceId: 'polar',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => n * 0.42),
      },
      {
        metric: 'SLEEP_DURATION',
        sourceId: 'polar',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 7.7 + n * 0.7),
      },
      {
        metric: 'STEPS',
        sourceId: 'polar',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.round(7100 + n * 2400)),
      },
      {
        metric: 'STEPS',
        sourceId: 'apple_health',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.round(6600 + n * 2200)),
      },
    );
  } else {
    // withings_home: Body & Vitals
    sources.push({
      id: 'withings',
      label: 'Withings',
      deviceHint: 'Body Comp + BPM Connect',
    });

    series.push(
      {
        metric: 'BLOOD_PRESSURE',
        sourceId: 'withings',
        points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 124 + d * 0.25 + n * 5).map(
          (pt) => ({
            ...pt,
            valueSecondary: Number((81 + (rand() - 0.5) * 6).toFixed(0)),
          }),
        ),
      },
      {
        metric: 'HEART_RATE',
        sourceId: 'withings',
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 70 + n * 4),
      },
      {
        metric: 'BODY_WEIGHT',
        sourceId: 'withings',
        points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 81.9 + d * 0.04 + n * 0.3),
      },
    );
  }

  // Use the same calendar-day and comparison logic as a connected case.
  for (const s of series) {
    s.unit ??= getMetricConfig(s.metric).unit;
    if (s.metric !== 'STEPS') continue;
    for (const p of s.points) {
      const day = midnight(Date.parse(p.ts));
      p.ts = p.periodStart = new Date(day).toISOString();
      p.periodEnd = new Date(Math.min(midnight(day, 1), nowMs)).toISOString();
    }
  }

  const latest = new Map<string, string>();
  for (const { sourceId, points } of series) {
    for (const { ts } of points) {
      if (Date.parse(ts) < nowMs && ts > (latest.get(sourceId) ?? '')) latest.set(sourceId, ts);
    }
  }

  return {
    patientId: `demo-${scenarioId}`,
    patientLabel: 'Demo Case #042 (Local Prototype)',
    rangeDays,
    sources: sources.map(s => ({ ...s, lastReadingAt: latest.get(s.id)! })),
    series,
    generatedAt: new Date(nowMs).toISOString(),
  };
}
