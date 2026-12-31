import assert from 'node:assert/strict';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { after, before, beforeEach, test } from 'node:test';
import express from 'express';

type Json = Record<string, unknown>;

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const [CASE_A, CASE_B, CASE_A_OLD, UNKNOWN] = [id(1), id(2), id(3), id(9)];
const [ANNA, MAX] = [id(101), id(102)];
const NOW = '2026-12-24T13:32:10Z';

// ---- stub db_lord
let cases: Json[] = [];
let caseReads = 0;
let asked: string[][] = [];
let answerNewest: ((res: http.ServerResponse) => void) | undefined;
const json = (res: http.ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end(JSON.stringify(body));
};
const heartRate = {
  measurement: 'heart-rate',
  timestamp: '2026-12-24T13:26:10Z',
  tags: { 'source-key': 'polar', 'device-id': ANNA, 'device-id-reference': `Patient/${ANNA}`, version: '2.2.0' },
  fields: { value: 72, source_platform: 'bluetooth-le', source_device_id: 'Polar 360', source_record_id: 'r1', t_ingested: 1 },
  last_hour: [[1798118770, 70], [1798119070, 72]],
};
const dbServer = http.createServer(async (req, res) => {
  const url = new URL(req.url!, 'http://stub');
  if (req.headers['x-legacy-operator-token'] !== process.env.DATABASE_OPERATOR_TOKEN) return json(res, 401, {});
  if (req.method === 'GET' && url.pathname === '/cases/') {
    caseReads += 1;
    return json(res, 200, { items: cases, next_page: null });
  }
  if (req.method === 'POST' && url.pathname === '/telemetry/newest') {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const ids = (JSON.parse(raw) as { patient_ids: string[] }).patient_ids;
    asked.push(ids);
    if (answerNewest) return answerNewest(res);
    return json(res, 200, {
      generated_at: NOW,
      patients: ids.map((patient_id) => ({ patient_id, items: patient_id === ANNA ? [heartRate] : [] })),
    });
  }
  return json(res, 404, {});
});
const listen = async (server: http.Server) => {
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
};

Object.assign(process.env, {
  PORT: '5198',
  NODE_ENV: 'development',
  API_PREFIX: '/api',
  USE_MOCK_DATA: 'false',
  LOG_LEVEL: 'trace',
  BACKEND_URL: 'http://127.0.0.1:5198',
  FRONTEND_REDIRECT_URL: 'http://127.0.0.1:5199',
  FRONTEND_ORIGINS: 'http://127.0.0.1:5199',
  DATABASE_API_URL: await listen(dbServer),
  DATABASE_API_TIMEOUT: '300',
  AUTH_SESSION_EXPIRY_SECONDS: '3600',
  MAGIC_LINK_EXPIRY_SECONDS: '600',
  TOKEN_ISSUER: 'synthetic-newest-values',
  JWT_SECRET: 'synthetic-newest-values-signing-key-at-least-32',
  CONTROL_WRITE_TOKEN: 'synthetic-newest-values-writer',
  API_TOKEN_SERVICE_TOKEN: 'synthetic-newest-values-token-service',
  DATABASE_OPERATOR_TOKEN: 'synthetic-newest-values-database-operator-32',
});
const { default: router } = await import('../src/api/routes/newestValues.js');
const { default: config } = await import('../src/config.js');

const appServer = http.createServer(express().use(express.json({ limit: '32kb' }), router));
let base = '';
const consoleMethods = ['log', 'warn', 'error'] as const;
const originals = consoleMethods.map((m) => console[m]);
let logs: string[] = [];

before(async () => {
  base = await listen(appServer);
  for (const m of consoleMethods) console[m] = (...args: unknown[]) => void logs.push(args.join(' '));
});
after(() => {
  consoleMethods.forEach((m, i) => (console[m] = originals[i]));
  for (const server of [appServer, dbServer]) {
    server.close();
    server.closeAllConnections();
  }
});

// Each test starts more than 5 minutes later, so that no cases are remembered.
let now = Date.now();
beforeEach((t) => {
  now += 3600_000;
  (t as unknown as { mock: typeof import('node:test').mock }).mock.method(Date, 'now', () => now);
  cases = [
    { id: CASE_A, patient_id: ANNA, status: 'ONGOING' },
    { id: CASE_B, patient_id: MAX, status: 'ONGOING' },
    { id: CASE_A_OLD, patient_id: ANNA, status: 'COMPLETED' },
  ];
  caseReads = 0;
  asked = [];
  logs = [];
  answerNewest = undefined;
});

const ask = async (body: unknown) => {
  const response = await fetch(`${base}/cases/newest-values`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  return { status: response.status, body: (await response.json()) as Json };
};
const statuses = (body: Json) => (body.cases as Json[]).map((c) => [c.caseId, c.status]);

test('answers in the given order and passes on only what the web app needs', async () => {
  const { status, body } = await ask({ caseIds: [CASE_B, CASE_A] });
  assert.equal(status, 200);
  assert.deepEqual(body, {
    generatedAt: NOW,
    cases: [
      { caseId: CASE_B, status: 'ok', items: [] },
      {
        caseId: CASE_A,
        status: 'ok',
        items: [
          {
            measurement: 'heart-rate',
            timestamp: '2026-12-24T13:26:10Z',
            tags: { 'source-key': 'polar' },
            fields: { value: 72, source_platform: 'bluetooth-le', source_device_id: 'Polar 360' },
            lastHour: [[1798118770, 70], [1798119070, 72]],
          },
        ],
      },
    ],
  });
});

test('two cases of one patient ask for the patient once', async () => {
  const { body } = await ask({ caseIds: [CASE_A, CASE_A_OLD, CASE_A] });
  assert.deepEqual(asked, [[ANNA]]);
  assert.deepEqual((body.cases as { items: Json[] }[]).map((c) => c.items.length), [1, 1]);
});

test('cases are remembered for 5 minutes', async () => {
  await Promise.all([ask({ caseIds: [CASE_A] }), ask({ caseIds: [CASE_B] })]);
  await ask({ caseIds: [CASE_A, CASE_B] });
  assert.equal(caseReads, 1);
  now += 5 * 60_000 + 1;
  await ask({ caseIds: [CASE_A] });
  assert.equal(caseReads, 2);
});

test('a new case is found at once, a deleted one reloads the cases only once', async () => {
  await ask({ caseIds: [CASE_A] });
  cases.push({ id: UNKNOWN, patient_id: MAX, status: 'PLANNED' });
  assert.deepEqual(statuses((await ask({ caseIds: [UNKNOWN] })).body), [[UNKNOWN, 'ok']]);
  assert.equal(caseReads, 2);

  for (let i = 0; i < 3; i++)
    assert.deepEqual(statuses((await ask({ caseIds: [id(8), CASE_A] })).body), [[id(8), 'not_found'], [CASE_A, 'ok']]);
  assert.equal(caseReads, 3);
});

test('an empty list still asks db_lord, but reads no cases', async () => {
  const { status, body } = await ask({ caseIds: [] });
  assert.equal(status, 200);
  assert.deepEqual(body, { generatedAt: NOW, cases: [] });
  assert.deepEqual(asked, [[]]);
  assert.equal(caseReads, 0);
});

test('switched off is 404 NOT_ENABLED, also with mock data', async () => {
  answerNewest = (res) => json(res, 404, { detail: 'NOT_ENABLED' });
  const off = await ask({ caseIds: [CASE_A] });
  assert.deepEqual([off.status, off.body.code], [404, 'NOT_ENABLED']);

  asked = [];
  Object.assign(config, { useMockData: true });
  try {
    const mock = await ask({ caseIds: [] });
    assert.deepEqual([mock.status, mock.body.code], [404, 'NOT_ENABLED']);
    assert.equal(asked.length, 0);
  } finally {
    Object.assign(config, { useMockData: false });
  }
});

test('every failure is 503, without case or patient IDs in the logs', async () => {
  const failures: ((res: http.ServerResponse) => void)[] = [
    (res) => json(res, 503, { input: ANNA }),
    (res) => json(res, 422, { input: ANNA }),
    (res) => json(res, 200, {}),
    (res) => res.destroy(),
    () => undefined, // no answer
  ];
  for (const failure of failures) {
    answerNewest = failure;
    const { status, body } = await ask({ caseIds: [CASE_A] });
    assert.deepEqual([status, body.code], [503, 'NEWEST_VALUES_UNAVAILABLE']);
  }
  assert.equal(logs.length, failures.length);
  for (const secret of [ANNA, CASE_A]) assert.ok(!logs.join().includes(secret));
});

test('up to 64 case IDs', async () => {
  const many = (count: number) => Array.from({ length: count }, (_, i) => id(i + 1000));
  assert.equal((await ask({ caseIds: many(64) })).status, 200);
  asked = [];
  for (const body of [{}, { caseIds: CASE_A }, { caseIds: [1] }, { caseIds: ['x'] }, { caseIds: many(65) }]) {
    const { status, body: answer } = await ask(body);
    assert.deepEqual([status, answer.code], [400, 'INVALID_CASE_IDS']);
  }
  assert.equal(asked.length, 0);
});
