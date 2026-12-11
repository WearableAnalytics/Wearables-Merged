import { test } from 'node:test';
import assert from 'node:assert/strict';
import { measurements, startFixture, CASE_ID } from './fixture.mjs';
import { summarize, concurrent } from './stats.mjs';

test('fixture scales with time range and retains deterministic values', () => {
  const start = Date.UTC(2026, 11, 1);
  const a = measurements(start, start + 86400000, 144);
  assert.equal(a.length, 144);
  assert.equal(measurements(start, start + 7 * 86400000, 144).length, 1008);
  assert.deepEqual(a, measurements(start, start + 86400000, 144));
  assert.ok(a.every((point) => Date.parse(point.timestamp) < start + 86400000));
});

test('nearest-rank percentiles handle unsorted and empty input', () => {
  const values = [10, 1, 7, 2];
  assert.deepEqual(summarize(values), { count: 4, min: 1, p50: 2, p95: 10, max: 10 });
  assert.deepEqual(values, [10, 1, 7, 2]);
  assert.equal(summarize([]), null);
});

test('concurrency helper actually overlaps workers', async () => {
  let active = 0, peak = 0;
  await concurrent(3, async () => {
    peak = Math.max(peak, ++active);
    await new Promise((resolve) => setTimeout(resolve, 10));
    active--;
  });
  assert.equal(peak, 3);
  assert.equal(active, 0);
});

test('fixture rejects invalid windows and returns expected count through HTTP', async () => {
  const fixture = await startFixture('.', 144);
  try {
    const endpoint = fixture.url + '/api/cases/' + CASE_ID + '/telemetry';
    assert.equal((await fetch(endpoint + '?start=bad&end=bad')).status, 400);
    const response = await fetch(endpoint + '?start=2026-12-01T00:00:00Z&end=2026-12-02T00:00:00Z');
    assert.equal(response.status, 200);
    assert.equal((await response.json()).items.length, 144);
    assert.equal((await fetch(fixture.url + '/api/unknown')).status, 404);
  } finally {
    await fixture.close();
  }
});
