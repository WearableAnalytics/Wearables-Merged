import type {
  FetchNewestValues,
  NewestPoint,
  Reading,
  NewestValuesCase,
  NewestValuesResponse,
  OverviewCase,
} from './types';

// Invented patients and values for `/dev/patient-overview`. No real person is meant.

const FIRST_NAMES = [
  'Max', 'Anna', 'Lukas', 'Jana', 'Peter', 'Mia', 'Emil', 'Clara', 'Noah', 'Ida',
  'Paul', 'Lena', 'Oskar', 'Greta', 'Anton', 'Frieda',
];
const LAST_NAMES = ['Muster', 'Beispiel', 'Probe', 'Test', 'Demo'];
const LONG_NAMES: Record<number, [string, string]> = {
  1: ['Anna-Katharina Friederike', 'Beispiel-Mustermann'],
  6: ['Maximilian Alexander', 'von Probe-Testhausen'],
};

/**
 * 80 cases, more than can be shown. The last one is a second case of the first patient.
 * Marked as pure, so that the production build leaves it out.
 */
export const INVENTED_CASES: OverviewCase[] = /* @__PURE__ */ Array.from({ length: 80 }, (_, index) => {
  const person = index === 79 ? 0 : index;
  const [firstName, lastName] = LONG_NAMES[person] ?? [
    FIRST_NAMES[person % FIRST_NAMES.length],
    LAST_NAMES[person % LAST_NAMES.length],
  ];
  const patientId = `invented-patient-${person + 1}`;
  return {
    caseId: `invented-case-${index + 1}`,
    patientId,
    hospitalCaseId: String(90001 + index),
    status: index % 7 === 5 ? 'inactive' : 'active',
    patient: {
      patientId,
      firstName,
      lastName,
      birthDate: new Date(Date.UTC(1940 + ((person * 17) % 66), (person * 5) % 12, 1 + ((person * 11) % 28))),
    },
  };
});

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

type InventedValue = {
  measurement: string;
  value: number;
  age: number;
  device: Record<string, string>;
  /** Time between two heart rates. */
  every?: number;
};

const POLAR = { source_platform: 'bluetooth-le', source_name: 'Polar 360', source_device_id: 'Polar 360' };
const GARMIN = { source_platform: 'garmin-connect', source_device_id: 'Garmin Venu 3' };
const WITHINGS = { source_platform: 'withings' };
const APPLE = { source_platform: 'apple-health', source_name: 'Apple Watch' };
const OURA = { source_platform: 'oura', source_device_id: 'gen4' };
const WHOOP = { source_platform: 'whoop', source_device_id: 'WHOOP 5.0' };
const GOOGLE = { source_platform: 'google-health', source_device_id: 'Pixel Watch 4' };

const point = (
  measurement: string,
  value: number,
  age: number,
  device: Record<string, string>,
  every?: number,
): InventedValue => ({ measurement, value, age, device, every });

/** Each patient gets one of these in turn. */
const PATTERNS: InventedValue[][] = [
  [point('heart-rate', 72, 4 * MINUTE, POLAR, 5 * MINUTE)],
  // Two devices and all five vitals
  [
    point('heart-rate', 88, 11 * MINUTE, GARMIN, MINUTE),
    point('blood-oxygen', 97, 8 * HOUR, GARMIN),
    point('respiratory-rate', 14, 8 * HOUR, GARMIN),
    point('body-temperature', 0.3, 8 * HOUR, GARMIN),
    point('body-temperature', 36.8, 2 * DAY, WITHINGS),
    point('blood-pressure-systolic', 124, 26 * HOUR, WITHINGS),
    point('blood-pressure-diastolic', 81, 26 * HOUR, WITHINGS),
  ],
  [point('heart-rate', 64, 3 * HOUR, APPLE), point('oxygen-saturation', 96, 9 * HOUR, APPLE)],
  // The newer average from Withings must not hide the reading from Polar
  [point('heart-rate', 79, 2 * MINUTE, POLAR, MINUTE), point('heart-rate', 61, MINUTE, WITHINGS)],
  [
    point('heart-rate', 58, 35 * MINUTE, OURA, 5 * MINUTE),
    point('blood-oxygen', 95, 6 * HOUR, OURA),
    point('respiratory-rate', 16, 6 * HOUR, OURA),
  ],
  [],
  [
    point('heart-rate', 104, 18 * MINUTE, GOOGLE),
    point('oxygen-saturation', 94, 50 * MINUTE, GOOGLE),
    point('respiratory-rate', 18, 7 * HOUR, GOOGLE),
    point('body-temperature', 37.4, 40 * MINUTE, GOOGLE),
  ],
  // Everything measured in the last hour
  [
    point('heart-rate', 93, MINUTE, GARMIN, MINUTE),
    point('blood-oxygen', 96, 6 * MINUTE, GARMIN),
    point('respiratory-rate', 17, 6 * MINUTE, GARMIN),
    point('body-temperature', 37.9, 20 * MINUTE, WITHINGS),
    point('blood-pressure-systolic', 131, 25 * MINUTE, WITHINGS),
    point('blood-pressure-diastolic', 84, 25 * MINUTE, WITHINGS),
  ],
  // Heart rate from WHOOP is an average and is left out
  [
    point('heart-rate', 66, 5 * HOUR, WHOOP),
    point('blood-oxygen', 98, 5 * HOUR, WHOOP),
    point('respiratory-rate', 15, 5 * HOUR, WHOOP),
  ],
];

export type InventedState = 'normal' | 'loading' | 'lost' | 'gone';

/** Cases that are gone in the state "gone": one unknown to the server, one also missing in the list. */
export const GONE_CASES = { onServer: 'invented-case-1', inList: 'invented-case-2' };

/** Answers like `POST /api/cases/newest-values`. */
export function createInventedFetch(state: InventedState): FetchNewestValues {
  let firstAskedAt: number | null = null;
  return async (caseIds) => {
    if (state === 'loading') return new Promise(() => {});
    firstAskedAt ??= Date.now();
    // The first answer arrives, to show that its values stay
    if (state === 'lost' && Date.now() - firstAskedAt > 5_000) throw new Error('Invented connection error');
    return getInventedAnswer(caseIds, state);
  };
}

function getInventedAnswer(caseIds: string[], state: InventedState): NewestValuesResponse {
  const now = Date.now();
  return {
    generatedAt: new Date(now).toISOString(),
    cases: caseIds.map((caseId): NewestValuesCase => {
      const gone = Object.values(GONE_CASES).includes(caseId);
      const index = INVENTED_CASES.findIndex((item) => item.caseId === caseId);
      if (index === -1 || (state === 'gone' && gone)) return { caseId, status: 'not_found' };
      return { caseId, status: 'ok', items: getInventedPoints(index, now) };
    }),
  };
}

function getInventedPoints(index: number, now: number): NewestPoint[] {
  // Whole steps of 5 minutes: ages grow between two readings, then a new reading arrives
  const latestStep = Math.floor(now / (5 * MINUTE)) * 5 * MINUTE;
  return PATTERNS[index % PATTERNS.length].map(({ measurement, value, age, device, every }) => ({
    measurement,
    timestamp: new Date(latestStep - age).toISOString(),
    tags: {},
    fields: { value: measurement === 'heart-rate' ? value + (index % 5) : value, ...device },
    ...(every ? { lastHour: getInventedHour(value + (index % 5), latestStep - age, every, index, now) } : {}),
  }));
}

/** Readings that end with the newest one. Every third patient has a gap of 20 minutes. */
function getInventedHour(value: number, newest: number, every: number, index: number, now: number): Reading[] {
  const readings: Reading[] = [];
  for (let time = newest; now - time <= HOUR; time -= every) {
    const minutes = time / MINUTE;
    if (index % 3 === 0 && every === MINUTE && newest - time > 15 * MINUTE && newest - time < 35 * MINUTE) continue;
    const wave = 7 * Math.sin(minutes / 9 + index) + 4 * Math.sin(minutes / 2.3 + index * 2);
    const effort = index % 4 === 3 ? 22 * Math.exp(-(((newest - time) / MINUTE - 30) ** 2) / 60) : 0;
    readings.unshift([time / 1000, Math.round(value + (time === newest ? 0 : wave + effort))]);
  }
  return readings;
}
