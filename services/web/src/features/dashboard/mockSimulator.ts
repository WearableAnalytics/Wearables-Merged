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

function isoHoursAgo(nowMs: number, hoursAgo: number): string {
  return new Date(nowMs - hoursAgo * 3600_000).toISOString();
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
  for (let h = totalHours; h >= 0; h -= stepHours) {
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
    const dt = new Date(nowMs - d * 86400_000);
    dt.setUTCHours(12, 0, 0, 0);
    points.push({
      ts: dt.toISOString(),
      value: Number(fn(d, (rand() - 0.5) * 2).toFixed(2)),
    });
  }
  return points;
}

function buildMultiNightHypnogram(
  nowMs: number,
  rangeDays: number,
  offsetMinutes: number,
): DataPoint[] {
  const latestStart = new Date(nowMs);
  latestStart.setUTCHours(23, 0, 0, 0);
  if (latestStart.getTime() > nowMs - 8 * 3600_000) {
    latestStart.setTime(latestStart.getTime() - 86400_000);
  }
  const nights = Math.min(30, Math.max(1, Math.round(rangeDays)));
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
  const allPoints: DataPoint[] = [];
  for (let d = nights - 1; d >= 0; d -= 1) {
    const jitterMins = ((d * 17) % 35) - 15;
    const baseMs = latestStart.getTime() - d * 86400_000 + (offsetMinutes + jitterMins) * 60_000;
    for (const entry of pattern) {
      allPoints.push({
        ts: new Date(baseMs + entry.mins * 60_000).toISOString(),
        value: stageNum[entry.stage],
        stage: entry.stage,
      });
    }
  }
  return allPoints;
}

export function generateSimulatedDashboard(
  scenarioId: SimulatorScenarioId,
  rangeDays: number,
): DashboardPayload {
  const nowMs = Date.now();
  const stepHours = rangeDays <= 1 ? 0.5 : rangeDays <= 7 ? 2 : 4;
  const rand = seededRandom(scenarioId.length * 997 + rangeDays * 31);

  const sources: SourceInfo[] = [];
  const series: MetricSeries[] = [];

  if (scenarioId === 'multi') {
    sources.push(
      {
        id: 'garmin',
        label: 'Garmin Connect',
        lastSyncedAt: isoHoursAgo(nowMs, 0.2),
        deviceHint: 'Forerunner 265',
      },
      {
        id: 'oura',
        label: 'Oura Ring',
        lastSyncedAt: isoHoursAgo(nowMs, 0.6),
        deviceHint: 'Gen 4',
      },
      {
        id: 'withings',
        label: 'Withings',
        lastSyncedAt: isoHoursAgo(nowMs, 5.5),
        deviceHint: 'Body Scan & BPM',
      },
    );

    // Garmin HR (with an intentional 6h gap)
    series.push({
      metric: 'HEART_RATE',
      sourceId: 'garmin',
      baselineMean: 66,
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
      baselineMean: 64,
      points: buildHourlySeries(nowMs, rangeDays, stepHours, rand, (_h, hour, n) => {
        const circadian = hour >= 0 && hour < 6 ? -12 : hour >= 16 && hour <= 18 ? 11 : 1;
        return Math.max(45, 63 + circadian + n * 3.5);
      }),
    });

    // HRV from both Garmin & Oura
    series.push({
      metric: 'HRV_RMSSD',
      sourceId: 'garmin',
      baselineMean: 54,
      points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 56 - d * 0.15 + n * 7),
    });
    series.push({
      metric: 'HRV_RMSSD',
      sourceId: 'oura',
      baselineMean: 58,
      points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 60 - d * 0.1 + n * 6),
    });

    // SpO2 from Garmin
    series.push({
      metric: 'SPO2',
      sourceId: 'garmin',
      baselineMean: 97.6,
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.min(100, 97.5 + n * 1.1)),
    });

    // Blood Pressure exclusively from Withings
    series.push({
      metric: 'BLOOD_PRESSURE',
      sourceId: 'withings',
      baselineMean: 121,
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 122 + n * 6).map((pt) => ({
        ...pt,
        valueSecondary: Number((77 + (rand() - 0.5) * 8).toFixed(0)),
      })),
    });

    // Sleep stages (Oura + Garmin offset)
    series.push({
      metric: 'SLEEP_STAGE',
      sourceId: 'oura',
      points: buildMultiNightHypnogram(nowMs, rangeDays, 0),
    });
    series.push({
      metric: 'SLEEP_STAGE',
      sourceId: 'garmin',
      points: buildMultiNightHypnogram(nowMs, rangeDays, 20),
    });
    series.push({
      metric: 'SLEEP_DURATION',
      sourceId: 'oura',
      baselineMean: 7.4,
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.max(5.2, 7.5 + n * 0.9)),
    });
    series.push({
      metric: 'SLEEP_DURATION',
      sourceId: 'garmin',
      baselineMean: 7.2,
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.max(5.0, 7.2 + n * 0.9)),
    });

    // Steps from Garmin
    series.push({
      metric: 'STEPS',
      sourceId: 'garmin',
      baselineMean: 7600,
      points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) =>
        Math.max(1800, Math.round(8100 + n * 3100)),
      ),
    });

    // Workouts from Garmin & Oura (plus test HR, distance & calories during each workout)
    const workoutTypes = ['RUNNING', 'WALKING', 'CYCLING', 'STRENGTH_TRAINING'];
    const workoutDays = Math.max(1, Math.min(rangeDays, 14));
    const garminWorkoutPts = Array.from({ length: workoutDays }, (_, idx) => {
      const tsMs = nowMs - (idx * 1.4 + 0.2) * 86400_000;
      const dur = 25 + Math.round(rand() * 40);
      return {
        tsMs,
        dur,
        activityType: workoutTypes[idx % workoutTypes.length],
      };
    });
    const ouraWorkoutPts = Array.from({ length: Math.max(1, Math.floor(workoutDays / 2)) }, (_, idx) => {
      const tsMs = nowMs - (idx * 2.1 + 0.5) * 86400_000;
      const dur = 20 + Math.round(rand() * 25);
      return {
        tsMs,
        dur,
        activityType: idx % 2 === 0 ? 'WALKING' : 'YOGA',
      };
    });
    // Include one overlapping multi-provider workout
    if (garminWorkoutPts.length > 0) {
      ouraWorkoutPts.unshift({
        tsMs: garminWorkoutPts[0].tsMs,
        dur: garminWorkoutPts[0].dur,
        activityType: 'WORKOUT',
      });
    }

    series.push({
      metric: 'WORKOUT',
      sourceId: 'garmin',
      points: garminWorkoutPts.map((w) => ({
        ts: new Date(w.tsMs).toISOString(),
        value: w.dur,
        durationMinutes: w.dur,
        activityType: w.activityType,
      })),
    });
    series.push({
      metric: 'WORKOUT',
      sourceId: 'oura',
      points: ouraWorkoutPts.map((w) => ({
        ts: new Date(w.tsMs).toISOString(),
        value: w.dur,
        durationMinutes: w.dur,
        activityType: w.activityType,
      })),
    });

    const appendWorkoutIntraday = (
      sourceId: string,
      workouts: Array<{ tsMs: number; dur: number; activityType: string }>,
    ) => {
      const hrSeries = series.find((s) => s.metric === 'HEART_RATE' && s.sourceId === sourceId);
      const distPts: Array<{ ts: string; value: number }> = [];
      const calPts: Array<{ ts: string; value: number }> = [];
      for (const w of workouts) {
        const isHigh = w.activityType === 'RUNNING' || w.activityType === 'CYCLING';
        const baseHr = isHigh ? 136 : w.activityType === 'STRENGTH_TRAINING' ? 118 : 102;
        const peakBump = isHigh ? 30 : 18;
        const stepsCount = Math.max(4, Math.floor(w.dur / 4));
        if (hrSeries) {
          for (let s = 0; s <= stepsCount; s += 1) {
            const frac = s / stepsCount;
            const curve = Math.sin(frac * Math.PI);
            const bpm = Math.round(baseHr + curve * peakBump + (rand() - 0.5) * 8);
            hrSeries.points.push({
              ts: new Date(w.tsMs + frac * w.dur * 60_000).toISOString(),
              value: bpm,
            });
          }
        }
        const kcal = Math.round(w.dur * (isHigh ? 10.5 : 5.2) + rand() * 35);
        calPts.push({ ts: new Date(w.tsMs).toISOString(), value: kcal });
        if (w.activityType === 'RUNNING' || w.activityType === 'WALKING' || w.activityType === 'CYCLING') {
          const speedKmh = w.activityType === 'CYCLING' ? 23 : w.activityType === 'RUNNING' ? 10.4 : 5.2;
          const distM = Math.round((w.dur / 60) * speedKmh * 1000);
          distPts.push({ ts: new Date(w.tsMs).toISOString(), value: distM });
        }
      }
      if (hrSeries) {
        hrSeries.points.sort((a, b) => a.ts.localeCompare(b.ts));
      }
      if (distPts.length > 0) {
        series.push({ metric: 'DISTANCE_WALKING_RUNNING', sourceId, unit: 'm', points: distPts });
      }
      if (calPts.length > 0) {
        series.push({ metric: 'CALORIES', sourceId, unit: 'kcal', points: calPts });
      }
    };
    appendWorkoutIntraday('garmin', garminWorkoutPts);
    appendWorkoutIntraday('oura', ouraWorkoutPts);

    // Body weight from Withings
    series.push({
      metric: 'BODY_WEIGHT',
      sourceId: 'withings',
      baselineMean: 74.6,
      points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 74.2 + d * 0.03 + n * 0.35),
    });
  } else if (scenarioId === 'garmin_only') {
    sources.push({
      id: 'garmin',
      label: 'Garmin Connect',
      lastSyncedAt: isoHoursAgo(nowMs, 0.15),
      deviceHint: 'Venu 3',
    });

    series.push(
      {
        metric: 'HEART_RATE',
        sourceId: 'garmin',
        baselineMean: 68,
        points: buildHourlySeries(nowMs, rangeDays, stepHours, rand, (_h, hour, n) => {
          const circadian = hour < 6 ? -10 : hour >= 17 && hour <= 19 ? 18 : 2;
          return Math.max(48, 67 + circadian + n * 5);
        }),
      },
      {
        metric: 'HRV_RMSSD',
        sourceId: 'garmin',
        baselineMean: 49,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 51 + n * 6),
      },
      {
        metric: 'SLEEP_STAGE',
        sourceId: 'garmin',
        points: buildMultiNightHypnogram(nowMs, rangeDays, 15),
      },
      {
        metric: 'SLEEP_DURATION',
        sourceId: 'garmin',
        baselineMean: 7.1,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 7.0 + n * 0.8),
      },
      {
        metric: 'STEPS',
        sourceId: 'garmin',
        baselineMean: 8400,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.round(8900 + n * 2800)),
      },
      // Unknown/custom metric
      {
        metric: 'VO2_MAX',
        label: 'VO₂ Max Estimate',
        unit: 'mL/kg/min',
        sourceId: 'garmin',
        baselineMean: 44.0,
        points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 44.8 - d * 0.04 + n * 0.3),
      },
    );
  } else if (scenarioId === 'polar_apple') {
    sources.push(
      {
        id: 'polar',
        label: 'Polar 360',
        lastSyncedAt: isoHoursAgo(nowMs, 0.4),
        deviceHint: 'Bluetooth + Flow',
      },
      {
        id: 'apple_health',
        label: 'Apple Health',
        lastSyncedAt: isoHoursAgo(nowMs, 0.9),
        deviceHint: 'iPhone 16',
      },
    );

    series.push(
      {
        metric: 'HEART_RATE',
        sourceId: 'polar',
        baselineMean: 62,
        points: buildHourlySeries(nowMs, rangeDays, stepHours, rand, (_h, hour, n) => {
          const circadian = hour < 6 ? -10 : hour >= 12 && hour <= 14 ? 10 : 1;
          return Math.max(46, 62 + circadian + n * 4);
        }),
      },
      {
        metric: 'HRV_RMSSD',
        sourceId: 'polar',
        baselineMean: 61,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 63 + n * 7),
      },
      {
        metric: 'SKIN_TEMPERATURE',
        sourceId: 'polar',
        baselineMean: 0.0,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => n * 0.42),
      },
      {
        metric: 'SLEEP_DURATION',
        sourceId: 'polar',
        baselineMean: 7.6,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 7.7 + n * 0.7),
      },
      {
        metric: 'STEPS',
        sourceId: 'polar',
        baselineMean: 6900,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.round(7100 + n * 2400)),
      },
      {
        metric: 'STEPS',
        sourceId: 'apple_health',
        baselineMean: 6500,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => Math.round(6600 + n * 2200)),
      },
    );
  } else {
    // withings_home: Body & Vitals
    sources.push({
      id: 'withings',
      label: 'Withings',
      lastSyncedAt: isoHoursAgo(nowMs, 2.2),
      deviceHint: 'Body Comp + BPM Connect',
    });

    series.push(
      {
        metric: 'BLOOD_PRESSURE',
        sourceId: 'withings',
        baselineMean: 128,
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
        baselineMean: 71,
        points: buildDailySeries(nowMs, rangeDays, rand, (_d, n) => 70 + n * 4),
      },
      {
        metric: 'BODY_WEIGHT',
        sourceId: 'withings',
        baselineMean: 82.4,
        points: buildDailySeries(nowMs, rangeDays, rand, (d, n) => 81.9 + d * 0.04 + n * 0.3),
      },
    );
  }

  return {
    patientId: `demo-${scenarioId}`,
    patientLabel: 'Demo Case #042 (Local Prototype)',
    rangeDays,
    sources,
    series,
    generatedAt: new Date(nowMs).toISOString(),
  };
}
