import test from 'node:test';
import assert from 'node:assert/strict';
import { adaptTelemetry, fetchCaseTelemetry, fetchLatestCaseTelemetryTimestamp } from '../src/features/dashboard/telemetryAdapter.ts';
import { comparisonText, dayCount, midnight, previousFortnight, summarizeSeries } from '../src/features/dashboard/measurementQuality.ts';
import { generateSimulatedDashboard } from '../src/features/dashboard/mockSimulator.ts';

process.env.TZ = 'Europe/Berlin';
const start = Date.parse('2026-04-04T00:00:00+02:00');
const hour = 3600000;
const day = [start, start + 24 * hour];
const iso = ms => new Date(ms).toISOString();
const watch = 'a'.repeat(64);
const phone = 'b'.repeat(64);

function steps(id, value, from, to, source = watch) {
  return {
    measurement: 'steps', timestamp: iso(from),
    tags: { 'source-key': source, valueUnit: '1' },
    fields: { value, source_platform: 'apple-health', source_record_id: id,
      period_start: iso(from), period_end: iso(to) },
  };
}

function adapt(items, window = day) {
  return adaptTelemetry(items, 'p1', 1, new Date(window[0]), new Date(window[1]));
}

function result(items, window = day) {
  return summarizeSeries(adapt(items, window).series[0], window);
}

const first = steps('001', 100, start, start + hour);
const second = steps('002', 200, start + hour, start + 2 * hour);

test('the card, table and daily chart share the same sum for unordered, adjacent intervals', () => {
  const s = result([second, first]);
  assert.equal(s.primaryValue, 300);
  assert.deepEqual(s.chart.points.map(p => p.value), [300]);
  assert.deepEqual([s.min, s.max, s.count, s.days], [300, 300, 2, 1]);
  assert.equal(s.delta, undefined);
});

test('same provider, different devices, overlapping times and same native ID stay separate', () => {
  const copy = { ...first, fields: { ...first.fields, collector_id: 'other' } };
  const raw = adapt([first, copy, second, steps('001', 90, start, start + hour, phone)]);
  assert.equal(new Set(raw.sources.map(s => s.label)).size, 2);
  assert.deepEqual(raw.series.map(s => summarizeSeries(s, day).primaryValue), [300, 90]);
  assert.equal(raw.sources[0].lastReadingAt, second.timestamp);
});

test('a conflict blocks only the affected series', () => {
  const raw = adapt([first, steps('001', 2, start, start + hour), steps('001', 3, start, start + hour, phone)]);
  assert.equal(summarizeSeries(raw.series[0], day).chart.issue, 'Conflicting source record');
  assert.equal(summarizeSeries(raw.series[1], day).primaryValue, 3);
});

for (const [issue, items] of [
  ['Overlapping intervals', [first, steps('003', 200, start + 10, start + 2 * hour)]],
  ['Unknown source', [steps('001', 100, start, start + hour, 'legacy')]],
  ['Missing interval', [{ ...first, fields: { value: 100 } }]],
  ['Invalid interval or value', [steps('001', -1, start, start + hour)]],
  ['Invalid interval or value', [steps('001', 0, start, start)]],
  ['Mixed or unexpected units', [first, { ...second, tags: { ...second.tags, valueUnit: 'm' } }]],
  ['Interval crosses range', [steps('001', 12, start, day[1] + 1)]],
  ['Missing measurement value', [{ ...first, fields: { ...first.fields, value: 'NaN' } }]],
]) {
  test('withhold an unsafe total for ' + issue, () => {
    const s = result(items);
    assert.equal(s.chart.issue, issue);
    assert.equal(s.primaryValue, undefined);
    assert.deepEqual(s.chart.points, []);
  });
}

test('even a microsecond of overlap is detected', () => {
  const left = structuredClone(first);
  left.fields.period_end = left.fields.period_end.replace('.000Z', '.000001Z');
  assert.equal(result([left, second]).chart.issue, 'Overlapping intervals');
});

test('a midnight endpoint is valid, straddling midnight is ambiguous, and empty days stay empty', () => {
  const window = [start, midnight(start, 3)];
  const end = midnight(start, 1);
  const items = [steps('1', 46, start, end), steps('2', 0, midnight(start, 2), window[1])];
  const s = result(items, window);
  assert.equal(dayCount(window), 3);
  assert.equal(s.days, 2);
  assert.deepEqual(s.chart.points.map(p => p.value), [46, 0]);
  assert.equal(s.primaryValue, 0);
  assert.equal(result([steps('1', 1, start, end + 1)], window).chart.issue, 'Interval crosses midnight');
});

test('a fortnight is 14 local days through either daylight-saving change', () => {
  for (const [end, hours] of [[start, 335], [Date.parse('2026-11-02T00:00:00+01:00'), 337]]) {
    const window = previousFortnight(end + hour);
    assert.equal(dayCount(window), 14);
    assert.equal(window[1], end);
    assert.equal((end - window[0]) / hour, hours);
  }
});

const history = Array.from({ length: 14 }, (_, i) =>
  steps(String(i), 25, midnight(start, i - 14), midnight(start, i - 13)));

test('a baseline uses only comparable days and skips partial-day deltas', () => {
  const prior = adapt(history, previousFortnight(start)).series[0];
  const current = adapt([first, second]).series[0];
  const summary = summarizeSeries(current, day, prior);
  assert.equal(summary.baseline, 25);
  assert.equal(summary.delta, 275);
  for (const invalid of [{ points: prior.points.slice(1) }, { unit: 'm' }, { sourceId: phone },
    { metric: 'OTHER' }, { issue: 'conflict' }, { unidentified: true }]) {
    assert.equal(summarizeSeries(current, day, { ...prior, ...invalid }).baseline, undefined);
  }
  const clipped = summarizeSeries(current, [start, start + 3 * hour], prior);
  assert.equal(clipped.partial, true);
  assert.equal(clipped.delta, undefined);
  assert.equal(clipped.primaryValue, 300);
});

test('daily averages have equal weight across differently sampled days', () => {
  const current = { metric: 'HEART_RATE', sourceId: watch, unit: '/min', points: [{ ts: iso(start), value: 75 }] };
  const points = history.map((p, i) => ({ ts: p.timestamp, value: i < 7 ? 60 : 80 }));
  points.push({ ts: iso(start - hour), value: 80 }, { ts: iso(start), value: 999 });
  const result = summarizeSeries(current, day, { ...current, points });
  assert.equal(result.baseline, 70);
  assert.equal(result.delta, 5);
});

test('HRV methods, temperature sites and active vs total energy remain distinct', () => {
  const items = ['heart-rate-variability-rmssd', 'heart-rate-variability-sdnn', 'skin-temperature',
    'body-temperature', 'active-energy-burned', 'total-calories'].map(measurement => ({ ...first, measurement }));
  assert.deepEqual(adapt(items).series.map(s => s.metric),
    ['HRV_RMSSD', 'HRV_SDNN', 'SKIN_TEMPERATURE', 'BODY_TEMPERATURE', 'CALORIES', 'TOTAL_CALORIES']);
});

test('a historical window uses the case route, valid session, exact times and case/patient binding', async t => {
  const range = { start: new Date(day[0]), end: new Date(day[1]) };
  const response = { caseId: 'c1', patientId: 'p1', items: [first, second] };
  t.mock.method(globalThis, 'fetch', async (url, opts) => {
    assert.equal(opts.credentials, 'include');
    const req = new URL(url, 'http://localhost');
    assert.equal(req.pathname, '/api/cases/c1/telemetry');
    assert.equal(req.searchParams.get('start'), range.start.toISOString());
    assert.equal(req.searchParams.get('end'), range.end.toISOString());
    return Response.json(response);
  });
  const read = () => fetchCaseTelemetry('/api', 'c1', 'p1', 1, undefined, range);
  const data = await read();
  assert.equal(summarizeSeries(data.series[0], data.window).primaryValue, 300);
  response.patientId = 'p2';
  await assert.rejects(read, /Unexpected case/);
  response.patientId = 'p1';
  response.caseId = 'c2';
  await assert.rejects(read, /Unexpected case/);
});

test('the Polar preview uses two real calculation paths and no fixed comparisons', () => {
  const live = generateSimulatedDashboard('polar_apple', 7, day[1] - 1);
  const runs = live.series.filter(s => s.metric === 'STEPS');
  assert.equal(runs.length, 2);
  for (const s of runs) {
    const summary = summarizeSeries(s, day);
    assert.ok(summary.primaryValue > 0);
    assert.equal(summary.baseline, undefined);
  }
});

test('comparison text agrees with rounded values in the table', () => {
  const pulse = { metric: 'HEART_RATE', sourceId: watch, unit: '/min', points: [{ ts: iso(start), value: 60.6 }] };
  const prior = { ...pulse, points: history.map(p => ({ ts: p.timestamp, value: 60.4 })) };
  const summary = summarizeSeries(pulse, day, prior);
  assert.equal(comparisonText(summary), '+1 vs. prior 14 days');
  assert.equal(comparisonText(summary, 1), '+0.2 vs. prior 14 days');
  assert.equal(comparisonText(summarizeSeries(pulse, day)), 'Insufficient history');
  assert.equal(comparisonText(summarizeSeries({ ...pulse, unidentified: true }, day, prior)), 'Unknown source');
});

test('interval order follows the measured period even if recorded later', () => {
  const recordedLater = { ...first, timestamp: iso(start + 3 * hour) };
  assert.equal(result([recordedLater, second]).primaryValue, 300);
});

test('the right edge of a window is exclusive and units are required for totals', () => {
  const next = steps('tomorrow', 500, day[1], day[1] + hour);
  assert.equal(result([first, next]).primaryValue, 100);
  assert.equal(result([{ ...first, tags: { 'source-key': watch } }]).chart.issue, 'Missing unit');
});

test('a simulated midnight boundary shows the last completed date exactly once', () => {
  const preview = generateSimulatedDashboard('polar_apple', 14, day[0]);
  for (const series of preview.series.filter(s => s.metric === 'STEPS')) {
    const summary = summarizeSeries(series, previousFortnight(day[0]));
    assert.equal(summary.days, 14);
    assert.equal(summary.partial, false);
    assert.equal(summary.chart.issue, undefined);
  }
  for (const source of preview.sources) {
    const times = preview.series.filter(s => s.sourceId === source.id).flatMap(s => s.points.map(p => Date.parse(p.ts)));
    assert.equal(Date.parse(source.lastReadingAt), Math.max(...times));
  }
});

test('a failed or cancelled historical request cannot be used as a baseline', async t => {
  t.mock.method(globalThis, 'fetch', async (_url, init) => {
    init.signal?.throwIfAborted();
    return new Response(null, { status: 403 });
  });
  const read = signal => fetchCaseTelemetry('/api', 'c1', 'p1', 14, signal);
  await assert.rejects(read(), /403/);
  await assert.rejects(read(AbortSignal.abort()), { name: 'AbortError' });
});

test('unidentified pulse samples show a latest reading without blending devices', () => {
  const pulse = (timestamp, value) => ({ timestamp, measurement: 'heart-rate',
    tags: { valueUnit: '/min', 'source-key': 'legacy' }, fields: { value } });
  const raw = adapt([pulse(iso(start), 55), pulse(iso(start + hour), 81)]);
  const summary = summarizeSeries(raw.series[0], day);
  assert.equal(summary.primaryValue, 81);
  assert.equal(summary.chart.unidentified, true);
  assert.equal(summary.baseline, undefined);
});

test('direct Polar history and live captures are labelled by their writer', () => {
  const data = adapt(['polar-band-history', 'polar-ble'].map((source_id, i) => ({
    ...first, measurement: 'heart-rate', tags: { valueUnit: '/min', 'source-key': [watch, phone][i] },
    fields: { source_platform: 'bluetooth-le', source_id, value: 65 },
  })));
  assert.deepEqual(data.sources.map(s => s.deviceHint), ['Bluetooth · band history', 'Bluetooth · live']);
  assert.ok(data.sources.every(s => s.label.startsWith('Polar')));
});

test('sleep stage aliases retain minute precision and overlapping stages cannot inflate sleep', () => {
  const stage = (measurement, minutes, value) => ({
    measurement, timestamp: iso(start + minutes * 60000), fields: { value },
    tags: { 'source-key': watch, valueUnit: 'min' },
  });
  const sleep = rows => summarizeSeries(adapt(rows).series.find(s => s.metric === 'SLEEP_DURATION'), day);
  const light = stage('sleep-light', 0, 60);
  assert.equal(sleep([light, stage('sleep-asleep-rem', 60, 30.25)]).primaryValue, 90.25 / 60);
  assert.equal(sleep([light, stage('sleep-deep', 35, 40)]).chart.issue, 'Overlapping sleep stages');
});

test('energy and distance use interval sums, while basal metabolic rate remains a rate', () => {
  const total = (measurement, valueUnit) => result([first, second].map(p =>
    ({ ...p, measurement, tags: { ...p.tags, valueUnit } }))).primaryValue;
  assert.equal(total('distance-cycling', 'm'), 300);
  assert.equal(total('active-energy-burned', 'kcal'), 300);
  assert.equal(total('basal-metabolic-rate', 'kcal/d'), 200);
});

test('Latest Data also checks both the requested case and participant', async t => {
  const payload = { caseId: 'c1', patientId: 'p1', latestTimestamp: first.timestamp };
  t.mock.method(globalThis, 'fetch', async () => Response.json(payload));
  assert.equal(await fetchLatestCaseTelemetryTimestamp('/api', 'c1', 'p1'), first.timestamp);
  await assert.rejects(fetchLatestCaseTelemetryTimestamp('/api', 'c1', 'p2'), /Unexpected latest/);
  await assert.rejects(fetchLatestCaseTelemetryTimestamp('/api', 'c2', 'p1'), /Unexpected latest/);
});

test('blood pressure displays the systolic and diastolic values from the same latest reading', () => {
  const bp = (at, systolic, diastolic) => ({
    measurement: 'blood-pressure', timestamp: iso(at),
    fields: { systolic, diastolic }, tags: { 'source-key': watch, valueUnit: 'mm[Hg]' },
  });
  const s = result([bp(start + hour, 121, 82), bp(start, 116, 74)]);
  assert.deepEqual([s.primaryValue, s.secondaryLatest], [121, 82]);
  assert.equal(s.baseline, undefined);
  assert.equal(result([bp(start, 116)]).chart.issue, 'Missing diastolic value');
});
