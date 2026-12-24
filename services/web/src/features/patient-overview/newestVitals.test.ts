import { expect, test } from 'vitest';
import { isOlderThanOneHour, pickNewestVitals } from './newestVitals';
import type { NewestPoint, Reading } from './types';

const NOW = Date.parse('2026-12-24T13:32:10Z');
const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
const ago = (ms: number) => new Date(NOW - ms).toISOString();

const point = (
  measurement: string,
  value: unknown,
  age: number,
  source: Record<string, unknown> = { source_platform: 'bluetooth-le', source_device_id: 'Polar 360' },
): NewestPoint => ({ measurement, timestamp: ago(age), tags: {}, fields: { value, ...source } });

const WITHINGS = { source_platform: 'withings' };
const WHOOP = { source_platform: 'whoop' };
const GARMIN = { source_platform: 'garmin-connect', source_device_id: 'Venu 3' };

const pick = (...points: NewestPoint[]) => pickNewestVitals(points, NOW);

test('takes the newest value of each vital, in a fixed order', () => {
  const { vitals } = pick(
    point('body-temperature', 36.84, 5 * MINUTE),
    point('respiratory-rate', 14, 5 * MINUTE),
    point('heart-rate', 70, 20 * MINUTE),
    point('heart-rate', 72.4, 6 * MINUTE),
    point('heart-rate', 71, 9 * MINUTE),
  );
  expect(vitals.map(({ key, value }) => [key, value])).toEqual([
    ['heartRate', '72'],
    ['breathing', '14'],
    ['temperature', '36.8'],
  ]);
  expect(vitals[0].measuredAt).toBe(ago(6 * MINUTE));
});

test('knows both names for SpO₂', () => {
  const { vitals } = pick(point('blood-oxygen', 95, 9 * MINUTE), point('oxygen-saturation', 97, 5 * MINUTE));
  expect(vitals).toMatchObject([{ key: 'spo2', value: '97' }]);
});

test('an average from Withings or WHOOP does not hide a real heart rate', () => {
  const { vitals, devices } = pick(
    point('heart-rate', 61, MINUTE, WITHINGS),
    point('heart-rate', 58, 2 * MINUTE, WHOOP),
    point('heart-rate', 72, 6 * MINUTE),
  );
  expect(vitals).toMatchObject([{ key: 'heartRate', value: '72', device: 'Polar 360' }]);
  expect(devices).toEqual(['Polar 360']);
});

test('the line comes from the device of the shown heart rate', () => {
  const withings = { ...point('heart-rate', 61, MINUTE, WITHINGS), lastHour: [[1, 61]] as Reading[] };
  const polar = { ...point('heart-rate', 72, 6 * MINUTE), lastHour: [[2, 72]] as Reading[] };
  const garmin = { ...point('heart-rate', 75, 9 * MINUTE, GARMIN), lastHour: [[3, 75]] as Reading[] };
  expect(pick(withings, polar, garmin).vitals).toMatchObject([{ value: '72', lastHour: [[2, 72]] }]);
});

test('leaves out the temperature from Garmin, but keeps its heart rate', () => {
  const { vitals } = pick(point('body-temperature', 0.3, MINUTE, GARMIN), point('heart-rate', 72, MINUTE, GARMIN));
  expect(vitals).toMatchObject([{ key: 'heartRate', device: 'Venu 3' }]);
});

test('names every device, the one of the heart rate first', () => {
  const { vitals, devices } = pick(
    point('body-temperature', 36.8, 2 * MINUTE, WITHINGS),
    point('heart-rate', 72, 30 * MINUTE, GARMIN),
  );
  expect(devices).toEqual(['Venu 3', 'Withings']);
  expect(vitals[1].device).toBe('Withings');
});

test.each([
  ['Garmin Connect', { source_platform: 'garmin-connect' }],
  ['Garmin Connect', { source_platform: 'garmin-connect', source_device_id: 'watch' }],
  ['Oura Ring Gen 4', { source_platform: 'oura', source_device_id: 'gen4' }],
  ['Galaxy Watch7', { source_platform: 'health-connect', source_name: 'Galaxy Watch7|via Galaxy S25 (Android 16)' }],
])('names the device %s', (name, source) => {
  expect(pick(point('blood-oxygen', 97, MINUTE, source)).devices).toEqual([name]);
});

test('reads the provider from the tags if the fields do not name it', () => {
  const tags = { 'source-device-id': 'cloud-connector:withings' };
  expect(pick({ ...point('blood-oxygen', 97, MINUTE, {}), tags }).devices).toEqual(['Withings']);
});

test('shows blood pressure only if both values were measured at the same time', () => {
  const systolic = (value: number, age: number) => point('blood-pressure-systolic', value, age, WITHINGS);
  const diastolic = (value: number, age: number) => point('blood-pressure-diastolic', value, age, WITHINGS);

  expect(pick(systolic(120, MINUTE)).vitals).toEqual([]);
  expect(pick(systolic(120, MINUTE), diastolic(80, 2 * MINUTE)).vitals).toEqual([]);
  expect(
    pick(systolic(120, 9 * MINUTE), diastolic(80, 9 * MINUTE), systolic(130, MINUTE), diastolic(85, 3 * MINUTE)).vitals,
  ).toMatchObject([{ key: 'bloodPressure', value: '120/80', measuredAt: ago(9 * MINUTE) }]);
});

test('does not pair blood pressure values of two devices', () => {
  const { vitals } = pick(
    point('blood-pressure-systolic', 120, MINUTE, WITHINGS),
    point('blood-pressure-diastolic', 80, MINUTE, GARMIN),
  );
  expect(vitals).toEqual([]);
});

test('leaves out times in the future, older than 7 days or unreadable', () => {
  const { vitals } = pick(
    point('heart-rate', 99, -MINUTE),
    point('heart-rate', 72, 6 * MINUTE),
    point('blood-oxygen', 97, 7 * DAY + 1),
    { ...point('respiratory-rate', 14, 0), timestamp: 'yesterday' },
  );
  expect(vitals).toMatchObject([{ key: 'heartRate', value: '72' }]);
});

test('leaves out values that are no number and unknown measurements', () => {
  const { vitals } = pick(
    point('heart-rate', null, MINUTE),
    point('blood-oxygen', '', MINUTE),
    point('respiratory-rate', 'NaN', MINUTE),
    point('steps', 4000, MINUTE),
    { measurement: 'body-temperature', timestamp: ago(MINUTE) },
  );
  expect(vitals).toEqual([]);
});

test('still names the device if none of its values can be shown', () => {
  expect(pick(point('heart-rate', 61, MINUTE, WHOOP))).toEqual({ vitals: [], devices: ['Whoop'] });
  expect(pick()).toEqual({ vitals: [], devices: [] });
});

test('a value is old after more than one hour', () => {
  expect(isOlderThanOneHour(ago(60 * MINUTE), NOW)).toBe(false);
  expect(isOlderThanOneHour(ago(60 * MINUTE + 1), NOW)).toBe(true);
});
