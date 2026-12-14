import assert from 'node:assert/strict';
import test from 'node:test';
import { adaptTelemetry } from '../../../web/src/features/dashboard/telemetryAdapter.ts';
import { summarizeSeries } from '../../../web/src/features/dashboard/measurementQuality.ts';

Object.assign(process.env, {
  PORT: '5198',
  NODE_ENV: 'development',
  API_PREFIX: '/api',
  USE_MOCK_DATA: 'false',
  LOG_LEVEL: 'error',
  BACKEND_URL: 'http://127.0.0.1:5198',
  FRONTEND_REDIRECT_URL: 'http://127.0.0.1:5199',
  FRONTEND_ORIGINS: 'http://127.0.0.1:5199',
  DATABASE_API_URL: 'http://127.0.0.1:5197',
  DATABASE_API_TIMEOUT: '1000',
  AUTH_SESSION_EXPIRY_SECONDS: '3600',
  MAGIC_LINK_EXPIRY_SECONDS: '600',
  TOKEN_ISSUER: 'synthetic-account-unit',
  JWT_SECRET: 'synthetic-account-unit-signing-key-at-least-32',
  CONTROL_WRITE_TOKEN: 'synthetic-account-unit-writer',
  API_TOKEN_SERVICE_TOKEN: 'synthetic-account-unit-token-service',
  DATABASE_OPERATOR_TOKEN: 'synthetic-account-unit-database-operator-32',
  BFF_TEST_MODE: 'true',
  ALLOW_DEV_AUTH_BYPASS: 'false',
});

const { databaseApiClient: client } = await import('../src/clients/databaseApi.js');

const start = '2026-04-04T00:00:00Z';
const end = '2026-04-05T00:00:00Z';
const tags = { 'device-id': 'p1', 'source-key': 's1', valueUnit: '1' };
const point = { measurement: 'steps', timestamp: start, tags, fields: { value: 100 } };
const wrong = { ...point, tags: { ...tags, 'patient-id': 'p2' } };

test('same patient aliases produce one series, separate sources and unit conflicts survive', async t => {
  const inputs = [
    point, wrong, { ...point, tags: { ...tags, 'device-id-reference': 'Patient/p2' } },
    { ...point, tags: { ...tags, 'source-key': 's2' } },
    { ...point, tags: { ...tags, valueUnit: 'm' } },
    { ...point, tags: { ...tags, host: 'replica' }, fields: { ...point.fields, t_ingested: 'copy' } },
    { ...point, tags: { 'patient_id': 'p1', 'source-key': 's1', valueUnit: '1' } },
  ];
  t.mock.method(globalThis, 'fetch', async () => new Response(inputs.map(p => JSON.stringify(p)).join('\n')));
  const result = await client.getPatientTelemetry('p1', start, end);
  assert.deepEqual(result.map(p => [p.tags['source-key'], p.tags.valueUnit]),
    [['s1', '1'], ['s2', '1'], ['s1', 'm']]);
});

test('legacy device matches cannot reveal another patient through Latest Data', async t => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({ items: [wrong] }));
  assert.equal(await client.getLatestTelemetryTimestamp('p1'), null);
});

test('malformed telemetry must not yield a plausible partial total', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify(point) + '\n{"measurement":'));
  await assert.rejects(client.getPatientTelemetry('p1', start, end), /Unreadable telemetry row/);
});

test('Latest Data follows the cursor when the first legacy result is for someone else', async t => {
  t.mock.method(globalThis, 'fetch', async (url: string) => {
    const params = new URL(url).searchParams;
    if (params.get('limit') === '1') {
      assert.equal(Date.parse(params.get('end')!) - Date.parse(params.get('start')!), 30 * 86400000);
    }
    if (!params.has('device-id')) return Response.json({ items: [] });
    if (params.get('end') === end) return Response.json({ items: [point] });
    return Response.json({ items: [{ ...wrong, timestamp: end }], has_more: true, next_end: end });
  });
  assert.equal(await client.getLatestTelemetryTimestamp('p1'), start);
});

test('one failed tag lookup must stop the dashboard from using an incomplete response', async t => {
  t.mock.method(globalThis, 'fetch', async (url: string) => new URL(url).searchParams.has('patient_id')
    ? new Response(null, { status: 503 }) : new Response(JSON.stringify(point)));
  await assert.rejects(client.getPatientTelemetry('p1', start, end), /Telemetry request failed/);
  await assert.rejects(client.getLatestTelemetryTimestamp('p1'), /Telemetry lookup failed/);
});

test('case telemetry to dashboard preserves separate source totals across repeated tag queries', async t => {
  const part = (index: number, value: number, key: string) => {
    const ts = (step: number) => new Date(Date.parse(start) + step * 60000).toISOString();
    return { ...point, timestamp: ts(index), tags: { ...tags, 'source-key': key },
      fields: { value, source_id: 'writer', source_platform: 'apple-health', source_record_id: String(index),
        period_start: ts(index), period_end: ts(index + 1) } };
  };
  const duplicate = part(0, 100, 'watch');
  const rows = [duplicate, { ...duplicate, fields: { ...duplicate.fields, collector_id: 'phone' } },
    part(1, 200, 'watch'), part(0, 90, 'phone'), wrong];
  t.mock.method(globalThis, 'fetch', async () => new Response(rows.map(p => JSON.stringify(p)).join('\n')));
  const items = await client.getPatientTelemetry('p1', start, end);
  const data = adaptTelemetry(items, 'p1', 1, new Date(start), new Date(end));
  const totals = data.series.map(s => [s.sourceId, summarizeSeries(s, data.window!).primaryValue]);
  assert.deepEqual(Object.fromEntries(totals), { watch: 300, phone: 90 });
});
