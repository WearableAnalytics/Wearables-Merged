import assert from 'node:assert/strict';
import test from 'node:test';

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
  TOKEN_ISSUER: 'synthetic-telemetry',
  JWT_SECRET: 'synthetic-telemetry-signing-key-at-least-32',
  CONTROL_WRITE_TOKEN: 'synthetic-telemetry-writer',
  API_TOKEN_SERVICE_TOKEN: 'synthetic-telemetry-token-service',
  DATABASE_OPERATOR_TOKEN: 'synthetic-telemetry-database-operator-32',
  BFF_TEST_MODE: 'true',
  ALLOW_DEV_AUTH_BYPASS: 'false',
});

const { databaseApiClient: client } = await import('../src/clients/databaseApi.js');

const start = '2026-04-04T00:00:00Z';
const end = '2026-04-05T00:00:00Z';
const tags = { 'device-id': 'p1', 'source-key': 's1', valueUnit: '1' };
const point = { measurement: 'steps', timestamp: start, tags, fields: { value: 100 } };
const wrong = { ...point, tags: { ...tags, 'patient-id': 'p2' } };

test('repeated patient aliases collapse while distinct sources and units survive', async t => {
  const inputs = [
    point,
    { ...point, tags: { ...tags, 'source-key': 's2' } },
    { ...point, tags: { ...tags, valueUnit: 'm' } },
    { ...point, tags: { ...tags, host: 'replica' }, fields: { ...point.fields, t_ingested: 'copy' } },
    { ...point, tags: { 'patient_id': 'p1', 'source-key': 's1', valueUnit: '1' } },
  ];
  const fetchMock = t.mock.method(globalThis, 'fetch', async (_url: string) =>
    new Response(inputs.map(p => JSON.stringify(p)).join('\n')));
  const result = await client.getPatientTelemetry('p1', start, end);
  assert.equal(fetchMock.mock.callCount(), 1);
  assert.equal(new URL(fetchMock.mock.calls[0].arguments[0]).searchParams.get('patient_id'), 'p1');
  assert.deepEqual(result.map(p => [p.tags['source-key'], p.tags.valueUnit]),
    [['s1', '1'], ['s2', '1'], ['s1', 'm']]);
});

test('a legacy device match cannot override an explicit patient or FHIR reference', async t => {
  const rows = [
    wrong,
    { ...point, tags: { ...tags, patient_id: 'p2' } },
    { ...point, tags: { ...tags, 'device-id-reference': 'Patient/p2' } },
    { ...point, tags: { 'patient-id': 'p1', 'device-id': 'p2' }, fields: { value: 42 } },
  ];
  t.mock.method(globalThis, 'fetch', async () => new Response(rows.map(p => JSON.stringify(p)).join('\n')));
  const items = await client.getPatientTelemetry('p1', start, end);
  assert.deepEqual(items.map(p => p.fields.value), [42]);
});

test('malformed telemetry fails the complete request', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify(point) + '\n{"measurement":'));
  await assert.rejects(client.getPatientTelemetry('p1', start, end), /Unreadable telemetry row/);
});

test('Latest asks once for the newest reading of the patient', async t => {
  const latest = '2026-04-04T23:59:58+00:00';
  const now = Date.parse(end);
  t.mock.method(Date, 'now', () => now);
  const fetchMock = t.mock.method(globalThis, 'fetch', async (_url: string) =>
    Response.json({ latest_timestamp: latest }));
  assert.equal(await client.getLatestTelemetryTimestamp('p1'), latest);
  assert.equal(fetchMock.mock.callCount(), 1);
  const url = new URL(fetchMock.mock.calls[0].arguments[0]);
  assert.equal(url.pathname, '/telemetry/latest');
  assert.deepEqual(Object.fromEntries(url.searchParams), { patient_id: 'p1', end: new Date(now).toISOString() });
});

test('Latest returns null without readings and rejects an invalid answer', async t => {
  let body: object = { latest_timestamp: null };
  t.mock.method(globalThis, 'fetch', async () => Response.json(body));
  assert.equal(await client.getLatestTelemetryTimestamp('p1'), null);
  for (body of [{}, { latest_timestamp: 'yesterday' }]) {
    await assert.rejects(client.getLatestTelemetryTimestamp('p1'), /Invalid telemetry time/);
  }
});

test('a failed lookup is reported', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response(null, { status: 503 }));
  await assert.rejects(client.getPatientTelemetry('p1', start, end), /Telemetry request failed/);
  await assert.rejects(client.getLatestTelemetryTimestamp('p1'), /Telemetry lookup failed/);
});

test('case telemetry preserves conflicting records and collapses copies with reordered fields', async t => {
  const fields = { source_record_id: '001', value: 100 };
  const rows = [
    { ...point, fields },
    { ...point, fields: { value: 100, source_record_id: '001' } },
    { ...point, fields: { ...fields, value: 200 } },
    { ...point, fields: { ...fields, source_record_id: '002' } },
  ];
  t.mock.method(globalThis, 'fetch', async () => new Response(rows.map(p => JSON.stringify(p)).join('\n')));
  const items = await client.getPatientTelemetry('p1', start, end);
  assert.deepEqual(items.map(p => [p.fields.source_record_id, p.fields.value]),
    [['001', 100], ['001', 200], ['002', 100]]);
});
