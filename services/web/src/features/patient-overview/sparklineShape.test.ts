import { expect, test } from 'vitest';
import { getSparkline } from './sparklineShape';
import type { Reading } from './types';

const END_S = 1_800_000_000;
/** [minutes ago, value] */
const line = (...readings: [number, number][]) =>
  getSparkline(readings.map(([minutes, value]): Reading => [END_S - minutes * 60, value]), END_S * 1000);

test('covers the full hour, so an old last reading leaves the right end empty', () => {
  expect(line([60, 60], [50, 90], [40, 60])?.paths).toEqual(['M0 100h0L16.7 0L33.3 100']);
});

test('does not draw across a gap, and shows a single reading as a dot', () => {
  expect(line([60, 60], [55, 90], [30, 60], [0, 90])?.paths).toEqual(['M0 100h0L8.3 0', 'M50 100h0', 'M100 0h0']);
});

test('keeps small changes small', () => {
  // 3 of 30 bpm around the middle, not the full height
  expect(line([10, 72], [5, 75])?.paths).toEqual(['M83.3 55h0L91.7 45']);
  expect(line([10, 72], [5, 72])?.paths).toEqual(['M83.3 50h0L91.7 50']);
});

test('names the lowest and highest value', () => {
  expect(line([10, 72], [5, 130], [0, 65])).toMatchObject({ low: 65, high: 130 });
});

test('needs two readings in the hour', () => {
  expect(line()).toBeNull();
  expect(line([5, 72])).toBeNull();
  expect(line([61, 70], [5, 72], [-1, 74])).toBeNull();
});
