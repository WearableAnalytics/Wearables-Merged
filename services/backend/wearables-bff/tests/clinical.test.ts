import assert from 'node:assert/strict';
import { after, before, beforeEach, test } from 'node:test';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import express from 'express';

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
  TOKEN_ISSUER: 'synthetic-clinical-unit',
  JWT_SECRET: 'synthetic-clinical-unit-signing-key-at-least-32',
  CONTROL_WRITE_TOKEN: 'synthetic-clinical-unit-writer',
  API_TOKEN_SERVICE_TOKEN: 'synthetic-clinical-unit-token-service',
  DATABASE_OPERATOR_TOKEN: 'synthetic-clinical-unit-database-operator-32',
});
const { clinicalRouter } = await import('../src/api/routes/clinical.js');

type Seen = { method: string; url: string; body: unknown };
const seen: Seen[] = [];
let upstreamStatus = 200;

const upstream = http.createServer((req, res) => {
  let raw = '';
  req.on('data', (c) => (raw += c));
  req.on('end', () => {
    seen.push({ method: req.method!, url: req.url!, body: raw ? JSON.parse(raw) : undefined });
    res.writeHead(upstreamStatus, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ ok: true }));
  });
});

let base = '';
let server: http.Server;

before(async () => {
  await new Promise<void>((r) => upstream.listen(0, '127.0.0.1', r));
  const up = `http://127.0.0.1:${(upstream.address() as AddressInfo).port}`;
  const app = express();
  app.use(express.json());
  app.use((req, _res, next) => {
    req.user = { email: 'dr.weber@example.test' } as typeof req.user;
    next();
  });
  app.use('/api/clinical', clinicalRouter({ chat: up, scheduler: up }));
  app.use('/api/off', clinicalRouter({}));
  server = app.listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

after(() => {
  server.close();
  upstream.close();
});

beforeEach(() => {
  seen.length = 0;
  upstreamStatus = 200;
});

const call = (path: string, method = 'GET', body?: unknown) =>
  fetch(`${base}${path}`, {
    method,
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

test('a chat path maps to the chat API under /api, query included', async () => {
  const res = await call('/api/clinical/chat/tasks/7?view=full');
  assert.equal(res.status, 200);
  assert.deepEqual(seen[0], { method: 'GET', url: '/api/tasks/7?view=full', body: undefined });
});

test('the user who asks comes from the session, whatever the body says', async () => {
  await call('/api/clinical/chat/chat', 'POST', { text: 'Why?', submitted_by: 'someone-else' });
  assert.deepEqual(seen[0].body, { text: 'Why?', submitted_by: 'dr.weber@example.test' });
});

test('scheduler writes carry the session user in the field each endpoint expects', async () => {
  await call('/api/clinical/scheduler/cohorts', 'POST', { name: 'Ward', patient_ids: ['a'] });
  await call('/api/clinical/scheduler/rules', 'POST', { spec: {} });
  await call('/api/clinical/scheduler/rules/4', 'PUT', { spec: {} });
  await call('/api/clinical/scheduler/rules/4/run-now', 'POST', {});
  await call('/api/clinical/scheduler/rules/4/mute', 'POST', { until: null, user: 'someone-else' });
  for (const action of ['activate', 'pause', 'archive']) {
    await call(`/api/clinical/scheduler/rules/4/${action}`, 'POST', {});
  }
  assert.deepEqual(
    seen.map((s) => s.body),
    [
      { name: 'Ward', patient_ids: ['a'], owner: 'dr.weber@example.test' },
      { spec: {}, user: 'dr.weber@example.test' },
      { spec: {}, user: 'dr.weber@example.test' },
      { user: 'dr.weber@example.test' },
      { until: null, user: 'dr.weber@example.test' },
      { user: 'dr.weber@example.test' },
      { user: 'dr.weber@example.test' },
      { user: 'dr.weber@example.test' },
    ],
  );
});

test('the list of chat questions holds only those of the session user', async () => {
  await call('/api/clinical/chat/tasks?trigger=chat&limit=5');
  await call('/api/clinical/chat/tasks?submitted_by=someone-else&limit=5');
  assert.deepEqual(
    seen.map((s) => s.url),
    [
      '/api/tasks?trigger=chat&limit=5&submitted_by=dr.weber%40example.test',
      '/api/tasks?limit=5&submitted_by=dr.weber%40example.test',
    ],
  );
});

test('a service that does not answer in time answers 504', async () => {
  const silent = http.createServer(() => undefined);
  await new Promise<void>((r) => silent.listen(0, '127.0.0.1', r));
  const app = express();
  app.use('/c', clinicalRouter({ chat: `http://127.0.0.1:${(silent.address() as AddressInfo).port}` }, { timeoutMs: 50 }));
  const s = app.listen(0, '127.0.0.1');
  await new Promise((r) => s.once('listening', r));
  const res = await fetch(`http://127.0.0.1:${(s.address() as AddressInfo).port}/c/chat/patients`);
  s.close();
  silent.closeAllConnections();
  silent.close();
  assert.equal(res.status, 504);
});

test('upstream errors pass through with their status and body', async () => {
  upstreamStatus = 400;
  const res = await call('/api/clinical/chat/chat', 'POST', { text: 'x' });
  assert.equal(res.status, 400);
  assert.deepEqual(await res.json(), { ok: true });
});

test('unknown services, odd paths and other methods are refused', async () => {
  assert.equal((await call('/api/clinical/other/x')).status, 404);
  assert.equal((await call('/api/clinical/chat/../admin')).status, 404);
  assert.equal((await call('/api/clinical/chat/tasks/1', 'DELETE')).status, 405);
  assert.equal(seen.length, 0);
});

test('a service without a configured URL answers 503', async () => {
  const res = await call('/api/off/chat/patients');
  assert.equal(res.status, 503);
});

test('an unreachable service answers 502', async () => {
  const app = express();
  app.use(express.json());
  app.use('/c', clinicalRouter({ chat: 'http://127.0.0.1:9' }));
  const s = app.listen(0, '127.0.0.1');
  await new Promise((r) => s.once('listening', r));
  const res = await fetch(`http://127.0.0.1:${(s.address() as AddressInfo).port}/c/chat/patients`);
  s.close();
  assert.equal(res.status, 502);
});
