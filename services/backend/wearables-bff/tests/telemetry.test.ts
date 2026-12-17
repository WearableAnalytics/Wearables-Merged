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
  t.mock.method(globalThis, 'fetch', async () => new Response(inputs.map(p => JSON.stringify(p)).join('\n')));
  const result = await client.getPatientTelemetry('p1', start, end);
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

test('legacy device matches cannot reveal another patient through Latest Data', async t => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({ items: [wrong] }));
  assert.equal(await client.getLatestTelemetryTimestamp('p1'), null);
});

test('malformed telemetry fails the complete request', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify(point) + '\n{"measurement":'));
  await assert.rejects(client.getPatientTelemetry('p1', start, end), /Unreadable telemetry row/);
});

test('Latest keeps the existing 24-hour window while skipping a legacy match for another patient', async t => {
  const now = Date.parse(end);
  const cursor = new Date(now - 1000).toISOString();
  const actual = new Date(now - 2000).toISOString();
  t.mock.method(Date, 'now', () => now);
  t.mock.method(globalThis, 'fetch', async (url: string) => {
    const params = new URL(url).searchParams;
    assert.equal(Date.parse(params.get('start')!), Date.parse(start));
    if (params.get('end') === cursor) {
      return Response.json({ items: [{ ...point, timestamp: actual }] });
    }
    assert.equal(Date.parse(params.get('end')!), now);
    if (!params.has('device-id')) return Response.json({ items: [] });
    return Response.json({ items: [{ ...wrong, timestamp: cursor }], has_more: true, next_end: cursor });
  });
  assert.equal(await client.getLatestTelemetryTimestamp('p1'), actual);
});

test('one failed tag lookup prevents a partial result', async t => {
  t.mock.method(globalThis, 'fetch', async (url: string) => {
    const query = new URL(url);
    if (query.searchParams.has('patient_id')) return new Response(null, { status: 503 });
    return query.pathname.endsWith('/stream')
      ? new Response(JSON.stringify(point))
      : Response.json({ items: [point] });
  });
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
