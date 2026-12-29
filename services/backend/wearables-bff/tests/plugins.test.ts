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
  DATABASE_API_URL: 'http://127.0.0.1:5196',
  DATABASE_API_TIMEOUT: '1000',
  AUTH_SESSION_EXPIRY_SECONDS: '3600',
  MAGIC_LINK_EXPIRY_SECONDS: '600',
  TOKEN_ISSUER: 'synthetic-plugins-unit',
  JWT_SECRET: 'synthetic-plugins-unit-signing-key-at-least-32',
  CONTROL_WRITE_TOKEN: 'synthetic-plugins-unit-writer',
  API_TOKEN_SERVICE_TOKEN: 'synthetic-plugins-unit-token-service',
  DATABASE_OPERATOR_TOKEN: 'synthetic-plugins-unit-database-operator-32',
});
const { parsePlugins, pluginsRouter } = await import('../src/api/routes/plugins.js');
const { ageOn } = await import('../src/services/index.js');

type Seen = { method: string; url: string; user: unknown; prefix: unknown; body: string };
const seen: Seen[] = [];
let patientSeen: unknown;
let mayView: (patientId: string, userId: string) => Promise<boolean>;
let answer: (res: http.ServerResponse) => void;
const plugin = http.createServer((req, res) => {
  let body = '';
  req.on('data', (chunk) => (body += chunk));
  req.on('end', () => {
    const { 'x-platform-user': user, 'x-forwarded-prefix': prefix } = req.headers;
    patientSeen = req.headers['x-platform-patient'];
    seen.push({ method: req.method!, url: req.url!, user, prefix, body });
    answer(res);
  });
});

const dashboards = [{ id: 'chrono-wear-rhythm', title: 'Daily rhythm', description: 'How strong is it?' }];
const pages = [...dashboards, { id: 'chrono-icu-room', title: 'Room', description: 'How does it look?', page: true }];
const list = parsePlugins(
  JSON.stringify([
    { name: 'chrono-wear', title: 'Rhythm', shortTitle: 'Wearable', icon: 'watch', revision: 'v0.1.0', api: true, exportRoles: ['admin', 'researcher'], dashboards },
    { name: 'quiet', title: 'No API' },
    { name: 'chrono-icu', title: 'Pages', api: true, configRoles: [], exportRoles: [], dashboards: pages },
  ]),
);
let base = '';
let user: unknown;
let server: http.Server;
const people = {
  admin: { userId: 'user-admin', email: 'admin@example.test', isAdmin: true, roles: [] },
  practitioner: { userId: 'user-weber', email: 'dr.weber@example.test', isAdmin: false, roles: ['practitioner'] },
  researcher: { userId: 'user-r', email: 'r@example.test', isAdmin: false, roles: ['researcher'] },
};

before(async () => {
  await new Promise<void>((r) => plugin.listen(0, '127.0.0.1', r));
  const app = express();
  app.use(express.json());
  app.use((req, _res, next) => {
    req.user = user as typeof req.user;
    next();
  });
  const url = `http://127.0.0.1:${(plugin.address() as AddressInfo).port}`;
  app.use('/api/plugins', pluginsRouter(list, {
    baseUrl: () => url,
    timeoutMs: 500,
    patientOf: async (token) => (token === 'good' ? { id: 'patient-1', age: 70, sex: 'female' } : undefined),
    mayView: (patientId, userId) => mayView(patientId, userId),
  }));
  server = app.listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}/api/plugins`;
});
after(() => {
  server.close();
  plugin.closeAllConnections();
  plugin.close();
});
beforeEach(() => {
  seen.length = 0;
  user = people.admin;
  mayView = async () => true;
  answer = (res) => res.writeHead(200, { 'content-type': 'application/json' }).end('{"ok":true}');
});

test('the list says what each role can do', async () => {
  const rights = async (person: unknown) => {
    user = person;
    const { plugins } = await (await fetch(base)).json();
    assert.deepEqual([plugins[1].canConfigure, plugins[1].canExport, plugins[1].dashboards], [false, false, []]);
    return [plugins[0].dashboards.length, plugins[0].canConfigure, plugins[0].canExport];
  };
  assert.deepEqual(await rights(people.admin), [1, true, true]);
  assert.deepEqual(await rights(people.practitioner), [1, false, false]);
  assert.deepEqual(await rights(people.researcher), [0, false, true]);
});

test('the list has the version and what the round button shows', async () => {
  const { plugins } = await (await fetch(base)).json();
  const { shortTitle, icon, version, hasApi } = plugins[0];
  assert.deepEqual({ shortTitle, icon, version, hasApi }, { shortTitle: 'Wearable', icon: 'watch', version: 'v0.1.0', hasApi: true });
  assert.deepEqual([plugins[1].shortTitle, plugins[1].version, plugins[1].hasApi], ['No API', null, false]);
});

test('settings are only for configRoles, exports only for exportRoles', async () => {
  for (const [person, path, status] of [
    [people.admin, '/chrono-wear/config', 200],
    [people.practitioner, '/chrono-wear/config', 403],
    [people.practitioner, '/chrono-wear/export/results.csv', 403],
    [people.researcher, '/chrono-wear/config', 403],
    [people.researcher, '/chrono-wear/config/schema', 200],
    [people.practitioner, '/chrono-wear/config/schema', 403],
    [people.researcher, '/chrono-wear/export/results.csv?patient=1', 200],
    [people.researcher, '/chrono-wear/fhir/$export', 200],
  ] as const) {
    user = person;
    assert.equal((await fetch(base + path)).status, status, `${person.email} ${path}`);
  }
  assert.deepEqual(seen.map((s) => s.url), ['/config', '/config/schema', '/export/results.csv?patient=1', '/fhir/$export']);
});

test('the user comes from the session, not from the request', async () => {
  await fetch(`${base}/chrono-wear/config/cosinor-hr`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json', 'x-platform-user': 'someone@else.test' },
    body: '{"minHoursOfDay":10}',
  });
  assert.deepEqual(seen, [
    {
      method: 'PUT',
      url: '/config/cosinor-hr',
      user: 'admin@example.test',
      prefix: '/api/plugins/chrono-wear',
      body: '{"minHoursOfDay":10}',
    },
  ]);
});

test('nothing else is reachable', async () => {
  for (const path of ['/quiet/config', '/other/config', '/chrono-wear/health', '/chrono-wear', '/chrono-wear/config/..%2Fhealth', '/chrono-wear/configuration'])
    assert.equal((await fetch(base + path)).status, 404, path);
  assert.equal((await fetch(`${base}/chrono-wear/export/results.csv`, { method: 'DELETE' })).status, 405);
  assert.equal(seen.length, 0);
});

test('a file keeps its name; a broken one does not look complete', async () => {
  answer = (res) => res.writeHead(200, { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="a.csv"' }).end('a,b\n');
  const file = await fetch(`${base}/chrono-wear/export/results.csv`);
  assert.equal(file.headers.get('content-disposition'), 'attachment; filename="a.csv"');
  assert.equal(file.headers.get('content-encoding'), 'gzip');
  assert.equal(await file.text(), 'a,b\n');
  answer = (res) => {
    res.writeHead(200, { 'content-type': 'text/csv' });
    res.write('a,b\n', () => res.destroy());
  };
  await assert.rejects(fetch(`${base}/chrono-wear/export/results.csv`).then((r) => r.text()));
});

test('a plugin that does not answer gives a readable error', async () => {
  answer = () => undefined;
  const response = await fetch(`${base}/chrono-wear/config`);
  assert.equal(response.status, 502);
  assert.equal((await response.json()).error, 'Rhythm is not available at the moment.');
});

test('a wrong plugin list stops the start', () => {
  assert.deepEqual(parsePlugins(undefined), []);
  assert.throws(() => parsePlugins('{"name":"x"}'), /PLUGINS/);
});

test('a page comes without rights, and its data only for the patient of the case token', async () => {
  const page = `${base}/chrono-icu/page/chrono-icu-room`;
  const data = (body: object) => fetch(`${page}/data`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  user = people.practitioner;
  answer = (res) => res.writeHead(200, { 'content-type': 'text/plain', 'set-cookie': 'a=b' }).end('<html></html>');
  const html = await fetch(page);
  assert.equal(await html.text(), '<html></html>');
  assert.match(html.headers.get('content-type')!, /^text\/html/);
  assert.equal(html.headers.get('set-cookie'), null);
  const policy = html.headers.get('content-security-policy')!;
  assert.match(policy, /^sandbox allow-scripts; default-src 'none';/);
  assert.doesNotMatch(policy, /allow-same-origin|connect-src/);

  answer = (res) => res.writeHead(200, { 'content-type': 'application/json' }).end('{"signals":[]}');
  const response = await data({ caseToken: 'good', patient: 'patient-2' });
  assert.deepEqual(await response.json(), { patient: { age: 70, sex: 'female' }, data: { signals: [] } });
  assert.equal(patientSeen, 'patient-1');

  seen.length = 0;
  for (const body of [{}, { caseToken: 'bad' }, { caseToken: { a: 1 } }]) assert.equal((await data(body)).status, 403);
  user = people.researcher;
  assert.equal((await fetch(page)).status, 403);
  assert.equal((await data({ caseToken: 'good' })).status, 403);
  user = people.admin;
  // a dashboard is not a page, and a plugin has only its own
  for (const path of ['/chrono-icu/page/chrono-wear-rhythm', '/chrono-wear/page/chrono-wear-rhythm', '/quiet/page/x', '/chrono-icu/config'])
    assert.notEqual((await fetch(base + path)).status, 200, path);
  assert.equal(seen.length, 0);
});

test('the data of a page needs access to the patient, also for admins', async () => {
  const data = () => fetch(`${base}/chrono-icu/page/chrono-icu-room/data`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{"caseToken":"good"}' });
  const asked: string[][] = [];
  mayView = async (...question) => (asked.push(question), question[1] === 'user-weber');
  user = people.practitioner;
  assert.equal((await data()).status, 200);
  seen.length = 0;
  user = people.admin;
  const refused = await data();
  assert.equal(refused.status, 403);
  assert.deepEqual(await refused.json(), { error: 'You do not have access to the data of this patient.' });
  assert.deepEqual(asked, [['patient-1', 'user-weber'], ['patient-1', 'user-admin']]);
  mayView = async () => { throw new Error('database down'); };
  assert.equal((await data()).status, 502);
  assert.equal(seen.length, 0);
});

test('only a clear yes of db_lord gives access', async () => {
  const { databaseApiClient } = await import('../src/clients/databaseApi.js');
  let reply: [number, string] = [200, '{"allowed":true}'];
  const urls: string[] = [];
  const database = http.createServer((req, res) => { urls.push(req.url!); res.writeHead(reply[0]).end(reply[1]); });
  await new Promise<void>((r) => database.listen(5196, '127.0.0.1', r));
  try {
    assert.equal(await databaseApiClient.mayView('p1', 'u1'), true);
    for (const body of ['{"allowed":false}', '{"allowed":"true"}', '{}']) {
      reply = [200, body];
      assert.equal(await databaseApiClient.mayView('p1', 'u1'), false, body);
    }
    reply = [404, '{}']; // an older db_lord
    await assert.rejects(databaseApiClient.mayView('p1', 'u1'));
    assert.equal(urls[0], '/patients/p1/viewers/u1');
  } finally {
    database.closeAllConnections();
    database.close();
  }
});

test('age in full years', () => {
  const day = new Date('2026-12-23T12:00:00Z');
  assert.deepEqual(
    ['1980-12-23', '1980-12-24', '2026-12-23', '2027-01-01', 'unknown', undefined].map((dob) => ageOn(day, dob)),
    [46, 45, 0, undefined, undefined, undefined],
  );
});
