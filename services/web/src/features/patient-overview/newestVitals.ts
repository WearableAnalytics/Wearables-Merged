import {
  extractSource,
  formatSourceLabel,
  isGenericDeviceHint,
} from '@/features/dashboard/telemetryAdapter';
import type { NewestPoint, Reading } from './types';

export type VitalKey = 'heartRate' | 'spo2' | 'breathing' | 'temperature' | 'bloodPressure';

export type NewestVital = {
  key: VitalKey;
  value: string;
  measuredAt: string;
  device: string;
  /** Readings of the same device in the last hour, oldest first. */
  lastHour?: Reading[];
};

export type NewestVitals = {
  /** In display order. Only vitals that exist. */
  vitals: NewestVital[];
  /** The device of the first vital comes first. */
  devices: string[];
};

const HOUR_MS = 3600_000;
const MAX_AGE_MS = 7 * 24 * HOUR_MS;

const VITAL_ORDER: VitalKey[] = ['heartRate', 'spo2', 'breathing', 'temperature', 'bloodPressure'];

const VITAL_OF_MEASUREMENT: Record<string, { key: VitalKey; decimals: number }> = {
  'heart-rate': { key: 'heartRate', decimals: 0 },
  'blood-oxygen': { key: 'spo2', decimals: 0 },
  'oxygen-saturation': { key: 'spo2', decimals: 0 },
  'respiratory-rate': { key: 'breathing', decimals: 0 },
  'body-temperature': { key: 'temperature', decimals: 1 },
};

// These sources store something else under the same name as a real reading.
const NOT_A_READING: Partial<Record<VitalKey, string[]>> = {
  heartRate: ['whoop', 'withings'], // average or maximum of a workout, a night or a day
  temperature: ['garmin'], // difference from normal, such as 0.3 °C
};

export const isOlderThanOneHour = (measuredAt: string, nowMs: number): boolean =>
  nowMs - Date.parse(measuredAt) > HOUR_MS;

function toNumber(value: unknown): number | null {
  if (typeof value === 'string' && value.trim() === '') return null;
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/** The model if the source sends it, otherwise the provider. */
function getDevice(sourceId: string, deviceHint: string | undefined): string {
  const model = deviceHint?.split('\n').find((line) => !isGenericDeviceHint(line));
  const provider = formatSourceLabel(sourceId);
  if (!model) return provider;
  // Oura only sends the generation, such as "Gen 4"
  return /^gen \d/i.test(model) ? `${provider} ${model}` : model;
}

/**
 * Picks the newest value of each vital.
 * @param nowMs When the server read the points. Later or more than 7 days older ones are left out.
 */
export function pickNewestVitals(points: NewestPoint[], nowMs: number): NewestVitals {
  const newest = new Map<VitalKey, NewestVital>();
  const keepNewest = (vital: NewestVital) => {
    const current = newest.get(vital.key);
    if (!current || Date.parse(vital.measuredAt) > Date.parse(current.measuredAt)) {
      newest.set(vital.key, vital);
    }
  };

  const allDevices = new Set<string>();
  const systolic = new Map<string, number>();
  const diastolic = new Map<string, { value: number; measuredAt: string; device: string }>();

  for (const { measurement, timestamp, tags, fields, lastHour } of points) {
    const measuredMs = Date.parse(timestamp);
    const value = toNumber(fields?.value);
    // Also leaves out times that cannot be read
    if (value === null || !(measuredMs <= nowMs && nowMs - measuredMs <= MAX_AGE_MS)) continue;

    const { id: sourceId, deviceHint } = extractSource(tags, fields);
    const device = getDevice(sourceId, deviceHint);
    allDevices.add(device);

    const pairKey = `${measuredMs} ${sourceId} ${device}`;
    if (measurement === 'blood-pressure-systolic') systolic.set(pairKey, value);
    if (measurement === 'blood-pressure-diastolic') {
      diastolic.set(pairKey, { value, measuredAt: timestamp, device });
    }

    const vital = VITAL_OF_MEASUREMENT[measurement];
    if (!vital || NOT_A_READING[vital.key]?.includes(sourceId)) continue;
    keepNewest({
      key: vital.key,
      value: value.toFixed(vital.decimals),
      measuredAt: timestamp,
      device,
      ...(vital.key === 'heartRate' && lastHour ? { lastHour } : {}),
    });
  }

  for (const [pairKey, { value, measuredAt, device }] of diastolic) {
    const upper = systolic.get(pairKey);
    if (upper === undefined) continue;
    keepNewest({
      key: 'bloodPressure',
      value: `${upper.toFixed(0)}/${value.toFixed(0)}`,
      measuredAt,
      device,
    });
  }

  const vitals = VITAL_ORDER.flatMap((key) => newest.get(key) ?? []);
  const devices = vitals.length > 0 ? new Set(vitals.map((vital) => vital.device)) : allDevices;
  return { vitals, devices: [...devices] };
}
