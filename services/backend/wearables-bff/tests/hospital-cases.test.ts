import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { after, before, beforeEach, test } from 'node:test';
import express from 'express';

const CASE_SYSTEM = 'https://example.org/fhir/sid/case-number';
const PATIENT_SYSTEM = 'https://example.org/fhir/sid/patient-number';
const LEVELS = 'http://fhir.de/CodeSystem/Kontaktebene';
const PATIENT_UUID = 'a1b2c3d4-e5f6-7890-abcd-ef1234567890';

type Json = Record<string, unknown>;
type Seen = { method: string; url: URL; headers: http.IncomingHttpHeaders; body?: Json };

const readBody = async (req: http.IncomingMessage) => {
  let raw = '';
  for await (const chunk of req) raw += chunk;
  return raw ? (JSON.parse(raw) as Json) : undefined;
};
const listen = async (server: http.Server) => {
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
};
const json = (res: http.ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end(typeof body === 'string' ? body : JSON.stringify(body));
};

// ---- stub FHIR server
let fhirSeen: Seen[] = [];
let answerFhir: (req: http.IncomingMessage, res: http.ServerResponse) => void;
const fhirServer = http.createServer((req, res) => {
  fhirSeen.push({ method: req.method!, url: new URL(req.url!, 'http://stub'), headers: req.headers });
  answerFhir(req, res);
});

// ---- stub db_lord with the rules that matter here: unique charite_id, filtered lists
let patients: Json[] = [];
let cases: Json[] = [];
let dbWrites: Seen[] = [];
let ignoreFilter = false;
let onPatientPost: (() => void) | undefined;
// The limit itself is tested in db_lord. The stub only counts different numbers per user.
let limitSeen: Json[] = [];
let answerLimit: ((res: http.ServerResponse) => void) | undefined;
let accessResponse: { mode: 'approved_staff' | 'patient_grants'; unrestricted: boolean; patient_ids: string[] } = {
  mode: 'approved_staff',
  unrestricted: true,
  patient_ids: [],
};
let createdGrants: Json[] = [];
const dbServer = http.createServer(async (req, res) => {
  const url = new URL(req.url!, 'http://stub');
  const body = await readBody(req);
  if (url.pathname === '/control/hospital-case-lookups') {
    if (answerLimit) return answerLimit(res);
    const known = new Set(
      limitSeen.filter((b) => b.user_hash === body!.user_hash).map((b) => b.case_hash),
    );
    const allowed = known.has(body!.case_hash) || known.size < 10;
    if (allowed) limitSeen.push(body!);
    return json(res, 200, { allowed, retry_after: allowed ? 0 : 1234 });
  }
  if (req.method === 'GET' && /^\/control\/access\/users\/[^/]+\/patients$/.test(url.pathname)) {
    return json(res, 200, accessResponse);
  }
  if (req.method === 'POST' && url.pathname === '/control/access/grants') {
    createdGrants.push(body!);
    return json(res, 201, { ...body, created_at: '2026-01-01T00:00:00Z' });
  }
  if (req.method === 'POST') dbWrites.push({ method: 'POST', url, headers: req.headers, body });
  if (req.method === 'GET' && url.pathname === '/patients/') {
    const wanted = url.searchParams.get('charite_id');
    const items = patients.filter((p) => ignoreFilter || !wanted || p.charite_id === wanted);
    return json(res, 200, { items, next_page: null });
  }
  if (req.method === 'POST' && url.pathname === '/patients/') {
    onPatientPost?.();
    if (patients.some((p) => p.charite_id === body!.charite_id))
      return json(res, 409, { code: 'unique_violation', input: body });
    const row = { id: `patient-${patients.length + 1}`, ...body };
    patients.push(row);
    return json(res, 201, row);
  }
  const activeCase = url.pathname.match(/^\/patients\/([^/]+)\/active-case$/);
  if (req.method === 'POST' && activeCase) {
    const active = cases.find((c) => c.patient_id === activeCase[1] && c.status !== 'COMPLETED');
    if (active) return json(res, 200, { created: false, case: active });
    const row = { id: `case-${cases.length + 1}`, patient_id: activeCase[1], status: 'PLANNED', ...body };
    cases.push(row);
    return json(res, 200, { created: true, case: row });
  }
  const [, kind, id, sub] = url.pathname.split('/');
  if (kind === 'patients' && sub === 'cases')
    return json(res, 200, cases.filter((c) => c.patient_id === id));
  const row = (kind === 'patients' ? patients : cases).find((r) => r.id === id);
  return row ? json(res, 200, row) : json(res, 404, {});
});

const fhirUrl = await listen(fhirServer);
const dbUrl = await listen(dbServer);
Object.assign(process.env, {
  PORT: '5198',
  NODE_ENV: 'development',
  API_PREFIX: '/api',
  USE_MOCK_DATA: 'false',
  LOG_LEVEL: 'trace',
  BACKEND_URL: 'http://127.0.0.1:5198',
  FRONTEND_REDIRECT_URL: 'http://127.0.0.1:5199',
  FRONTEND_ORIGINS: 'http://127.0.0.1:5199',
  DATABASE_API_URL: dbUrl,
  DATABASE_API_TIMEOUT: '1000',
  AUTH_SESSION_EXPIRY_SECONDS: '3600',
  MAGIC_LINK_EXPIRY_SECONDS: '600',
  TOKEN_ISSUER: 'synthetic-hospital-unit',
  JWT_SECRET: 'synthetic-hospital-unit-signing-key-at-least-32',
  CONTROL_WRITE_TOKEN: 'synthetic-hospital-unit-writer',
  API_TOKEN_SERVICE_TOKEN: 'synthetic-hospital-unit-token-service',
  DATABASE_OPERATOR_TOKEN: 'synthetic-hospital-unit-database-operator-32',
  HOSPITAL_CASE_SOURCE: 'fhir',
  // The trailing slash must not cost the /fhir path.
  FHIR_BASE_URL: `${fhirUrl}/fhir/`,
  FHIR_TIMEOUT_MS: '150',
  FHIR_CASE_ID_SYSTEM: CASE_SYSTEM,
  FHIR_PATIENT_ID_SYSTEM: PATIENT_SYSTEM,
  FHIR_USERNAME: '',
  FHIR_PASSWORD: '',
});
const { default: router } = await import('../src/api/routes/hospitalCases.js');
const { caseService, patientService } = await import('../src/services/index.js');
const { toChariteId } = await import('../src/services/hospitalCases.js');
const { FhirClient } = await import('../src/clients/fhirClient.js');

const app = express();
app.use(express.json());
app.use((req, _res, next) => {
  if (userId) req.user = { userId } as typeof req.user;
  next();
});
app.use('/api', router);
const appServer = http.createServer(app);
let base = '';
let userId = 'user-1';

const consoleMethods = ['log', 'warn', 'error'] as const;
const originals = consoleMethods.map((m) => console[m]);
let logs: string[] = [];

before(async () => {
  base = await listen(appServer);
  for (const m of consoleMethods) console[m] = (...args: unknown[]) => void logs.push(args.join(' '));
});
after(() => {
  consoleMethods.forEach((m, i) => (console[m] = originals[i]));
  for (const server of [appServer, fhirServer, dbServer]) {
    server.close();
    server.closeAllConnections();
  }
});
beforeEach(() => {
  fhirSeen = [];
  dbWrites = [];
  patients = [];
  cases = [];
  logs = [];
  ignoreFilter = false;
  onPatientPost = undefined;
  limitSeen = [];
  answerLimit = undefined;
  accessResponse = { mode: 'approved_staff', unrestricted: true, patient_ids: [] };
  createdGrants = [];
  userId = 'user-1';
  answerWith(patient(), encounter());
});

const patient = (changes: Json = {}): Json => ({
  resourceType: 'Patient',
  id: 'p1',
  identifier: [{ system: PATIENT_SYSTEM, value: PATIENT_UUID }],
  name: [{ use: 'official', family: 'Mustermann', given: ['Max'] }],
  gender: 'male',
  birthDate: '1980-01-01',
  ...changes,
});
const encounter = (changes: Json = {}, level = 'einrichtungskontakt'): Json => ({
  resourceType: 'Encounter',
  id: `e-${level}`,
  status: 'in-progress',
  identifier: [{ system: CASE_SYSTEM, value: 'C-123456' }],
  type: [{ coding: [{ system: LEVELS, code: level }] }],
  subject: { reference: 'Patient/p1' },
  ...changes,
});
const bundle = (resources: Json[], extra: Json = {}): Json => ({
  resourceType: 'Bundle',
  type: 'searchset',
  entry: resources.map((resource) => ({ resource })),
  ...extra,
});
const answerWith = (...resources: Json[]) => {
  answerFhir = (_req, res) => json(res, 200, bundle(resources));
};
const lookup = async (id = 'C-123456') => {
  const res = await fetch(`${base}/api/hospital/cases/${encodeURIComponent(id)}`);
  return { status: res.status, body: (await res.json()) as Json };
};
const create = async (hospitalCaseId: unknown = 'C-123456') => {
  const res = await fetch(`${base}/api/cases/from-hospital-case`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ hospitalCaseId }),
  });
  return { status: res.status, body: (await res.json()) as Json };
};

test('a case is found by its exact number and system', async () => {
  const { status, body } = await lookup();
  assert.equal(status, 200);
  assert.deepEqual(body, {
    hospitalCaseId: 'C-123456',
    firstName: 'Max',
    lastName: 'Mustermann',
    birthDate: '1980-01-01',
    patientNumber: PATIENT_UUID,
    sex: 'male',
  });
  const [{ url, headers }] = fhirSeen;
  assert.equal(url.pathname, '/fhir/Encounter');
  assert.equal(url.searchParams.get('identifier'), `${CASE_SYSTEM}|C-123456`);
  assert.equal(url.searchParams.get('_include'), 'Encounter:patient');
  assert.equal(headers.authorization, undefined);
});

test('an unknown number answers 404, also when total is null or entry is missing', async () => {
  for (const body of [
    bundle([]),
    bundle([], { total: null }),
    { resourceType: 'Bundle', type: 'searchset', total: null },
  ]) {
    answerFhir = (_req, res) => json(res, 200, body);
    assert.equal((await lookup()).status, 404);
    assert.equal((await create()).status, 404);
  }
  assert.equal(dbWrites.length, 0);
});

test('encounters without the requested number are not used', async () => {
  answerWith(patient(), encounter({ identifier: [{ system: CASE_SYSTEM, value: 'C-999999' }] }));
  assert.equal((await lookup()).status, 404);
  answerWith(patient(), encounter({ identifier: [{ system: 'https://other.example', value: 'C-123456' }] }));
  assert.equal((await lookup()).status, 404);
  answerWith(patient(), encounter({ status: 'entered-in-error' }));
  assert.equal((await lookup()).status, 404);
});

test('numbers that could match several cases never reach the FHIR server', async () => {
  for (const id of ['C-1,C-2', 'x|C-1', 'C-*', 'C-1 C-2', 'C-1&_count=9', 'a'.repeat(65)]) {
    assert.equal((await lookup(id)).status, 400, id);
    assert.equal((await create(id)).status, 400, id);
  }
  assert.equal((await create(42)).status, 400);
  assert.equal((await create('  ')).status, 400);
  assert.equal(fhirSeen.length, 0);
});

test('with several encounters the hospital-level one decides', async () => {
  answerWith(
    encounter({ subject: undefined }, 'versorgungsstellenkontakt'),
    encounter({ subject: { reference: `${fhirUrl}/fhir/Patient/p1/_history/3` } }, 'abteilungskontakt'),
    encounter(),
    patient(),
  );
  assert.equal((await lookup()).status, 200);
});

test('matches that point to different patients are an error, whatever their level', async () => {
  answerWith(
    encounter(),
    encounter({ subject: { reference: 'Patient/p2' } }, 'abteilungskontakt'),
    patient(),
    patient({ id: 'p2' }),
  );
  for (const result of [await lookup(), await create()]) {
    assert.equal(result.status, 502);
    assert.equal(result.body.code, 'HOSPITAL_CASE_AMBIGUOUS');
  }
  assert.equal(dbWrites.length, 0);
});

test('a second result page is read, so it cannot hide another patient', async () => {
  answerFhir = (req, res) =>
    json(res, 200, req.url!.includes('page=2')
      ? bundle([encounter({ subject: { reference: 'Patient/p2' } }), patient({ id: 'p2' })])
      : bundle([encounter(), patient()], { link: [{ relation: 'next', url: `${fhirUrl}/fhir/Encounter?page=2` }] }));
  assert.equal((await lookup()).body.code, 'HOSPITAL_CASE_AMBIGUOUS');
  assert.equal(fhirSeen.length, 2);
});

test('endless pages and pages on another server are refused', async () => {
  for (const url of [`${fhirUrl}/fhir/Encounter?again`, 'http://127.0.0.1:9/fhir/Encounter?page=2']) {
    answerFhir = (_req, res) => json(res, 200, bundle([encounter(), patient()], { link: [{ relation: 'next', url }] }));
    const { status, body } = await lookup();
    assert.equal(status, 502);
    assert.equal(body.code, 'FHIR_BAD_RESPONSE');
  }
});

test('a missing patient reference, patient number or name is an error and creates nothing', async () => {
  for (const resources of [
    [encounter({ subject: undefined }), patient()],
    [encounter(), patient({ identifier: [{ system: 'https://other.example', value: '1' }] })],
    [encounter(), patient({ name: undefined })],
    [encounter(), patient({ name: [] })],
    [encounter(), patient({ name: [{ use: 'official', family: ' ', given: [''] }] })],
  ]) {
    answerWith(...resources);
    for (const { status, body } of [await lookup(), await create()]) {
      assert.equal(status, 502);
      assert.equal(body.code, 'HOSPITAL_CASE_INCOMPLETE');
    }
  }
  assert.equal(dbWrites.length, 0);
});

/** The search returns only the Encounter; the Patient is answered separately. */
const answerSeparately = (status: number, body: unknown, changes: Json = {}) => {
  answerFhir = (req, res) =>
    req.url!.startsWith('/fhir/Encounter')
      ? json(res, 200, bundle([encounter(changes)], { total: null }))
      : json(res, status, body);
};

test('a patient left out of the search result is read once from the same server', async () => {
  answerSeparately(200, patient());
  const { status, body } = await lookup();
  assert.equal(status, 200);
  assert.equal(body.lastName, 'Mustermann');
  assert.deepEqual(fhirSeen.map((s) => s.url.pathname), ['/fhir/Encounter', '/fhir/Patient/p1']);
});

test('a patient that cannot be read is an error and creates nothing', async () => {
  const notFound = { resourceType: 'OperationOutcome', issue: [{ severity: 'error', code: 'not-found' }] };
  for (const [answerStatus, answer, code] of [
    [404, notFound, 'HOSPITAL_CASE_INCOMPLETE'],
    [410, {}, 'HOSPITAL_CASE_INCOMPLETE'],
    [400, notFound, 'HOSPITAL_CASE_INCOMPLETE'],
    [400, { resourceType: 'OperationOutcome', issue: [{ code: 'invalid' }] }, 'FHIR_BAD_RESPONSE'],
    [403, {}, 'FHIR_BAD_RESPONSE'],
    [200, patient({ id: 'someone-else' }), 'FHIR_BAD_RESPONSE'],
  ] as [number, unknown, string][]) {
    answerSeparately(answerStatus, answer);
    for (const { status, body } of [await lookup(), await create()]) {
      assert.equal(status, 502);
      assert.equal(body.code, code);
    }
  }
  assert.equal(fhirSeen.length, 6 * 2 * 2);
  assert.equal(dbWrites.length, 0);
});

test('only a relative patient reference is followed', async () => {
  for (const reference of [
    `${fhirUrl}/fhir/Patient/p1`, 'http://127.0.0.1:9/Patient/p1', '//127.0.0.1:9/Patient/p1',
    'Patient/..', 'Patient/p1?x=1', '../Patient/p1',
  ]) {
    fhirSeen = [];
    answerSeparately(200, patient(), { subject: { reference } });
    const { status, body } = await lookup();
    assert.equal(status, 502, reference);
    assert.equal(body.code, 'HOSPITAL_CASE_INCOMPLETE', reference);
    assert.equal(fhirSeen.length, 1, reference);
  }
});

test('the time limit covers both requests together', async () => {
  answerFhir = (req, res) =>
    void setTimeout(
      () => json(res, 200, req.url!.startsWith('/fhir/Encounter') ? bundle([encounter()]) : patient()),
      100, // each is within the limit of 150 ms, both together are not
    );
  assert.equal((await lookup()).status, 504);
});

test('an identifier system with a non-ASCII letter is encoded', async () => {
  const system = 'https://example.org/sid/prüfnummer';
  let raw = '';
  answerFhir = (req, res) => {
    raw = req.url!;
    json(res, 200, bundle([]));
  };
  await new FhirClient({ baseUrl: `${fhirUrl}/fhir`, timeoutMs: 1000 })
    .searchEncountersByIdentifier(system, '0012345');
  assert.match(raw, /pr%C3%BCfnummer%7C0012345/);
  assert.equal(fhirSeen[0].url.searchParams.get('identifier'), `${system}|0012345`);
});

test('a missing or partial birth date stays unknown', async () => {
  for (const birthDate of [undefined, '1948', '1948-05', '1948-02-31']) {
    answerWith(patient({ birthDate }), encounter());
    const { status, body } = await lookup();
    assert.equal(status, 200);
    // Left out, not null: the web client would show null as 1 January 1970.
    assert.equal('birthDate' in body, false);
  }
  const created = await create();
  assert.equal(created.status, 201);
  assert.equal('dob' in dbWrites[0].body!, false);

  // The verifier needs day and month, so there is none.
  const verified = await caseService.verifyCaseToken(created.body.caseToken as string);
  assert.equal(verified?.patientVerifier, undefined);
  assert.equal(verified?.caseRecord.caseId, created.body.caseId);
});

test('gender becomes sex, and unknown is not stored as other', async () => {
  for (const [gender, sex] of [
    ['female', 'female'], ['male', 'male'], ['other', 'other'], ['unknown', undefined], [undefined, undefined],
  ]) {
    patients = [];
    cases = [];
    dbWrites = [];
    answerWith(patient({ gender }), encounter());
    assert.equal((await create()).status, 201);
    assert.equal(dbWrites[0].body!.sex, sex);
  }
});

test('the case is created for a new patient with the hospital identity', async () => {
  answerWith(patient({ name: [{ use: 'maiden', family: 'Alt' }, { use: 'official', family: 'von Muster', given: ['Eva', 'Maria'] }] }), encounter());
  const { status, body } = await create();
  assert.equal(status, 201);
  assert.deepEqual(dbWrites.map((w) => w.body), [
    { charite_id: PATIENT_UUID, name: 'Eva von Muster', sex: 'male', dob: '1980-01-01' },
    { hospital_case_id: 'C-123456' },
  ]);
  assert.equal(dbWrites[1].url.pathname, '/patients/patient-1/active-case');
  assert.equal(body.patientId, 'patient-1');
  assert.equal(body.caseId, 'case-1');
});

test('patients match by number and never by name', async () => {
  patients = [{ id: 'same-name', charite_id: 'b2c3d4e5-f6a7-8901-bcde-f12345678901', name: 'Max Mustermann' }];
  ignoreFilter = true; // as if db_lord did not know the filter
  const { status, body } = await create();
  assert.equal(status, 201);
  assert.notEqual(body.patientId, 'same-name');
});

test('an active case is reused, also for another case number; a closed one is not', async () => {
  patients = [{ id: 'known', charite_id: PATIENT_UUID, name: 'Max Mustermann' }];
  cases = [{ id: 'old', patient_id: 'known', status: 'COMPLETED' }];
  const first = await create();
  assert.equal(first.status, 201);

  answerWith(patient(), encounter({ identifier: [{ system: CASE_SYSTEM, value: '1000004' }] }));
  const second = await create('1000004');
  assert.equal(second.status, 200);
  assert.equal(second.body.caseId, first.body.caseId);
  assert.equal(second.body.patientId, 'known');

  // The case keeps the number it was created from, and older cases have none.
  assert.equal((await caseService.getCase(String(first.body.caseId)))?.hospitalCaseId, 'C-123456');
  const listed = await patientService.getPatientCases('known');
  assert.deepEqual(listed?.map((c) => c.hospitalCaseId), [undefined, 'C-123456']);
});

test('a patient created by a parallel request is used', async () => {
  onPatientPost = () => {
    patients = [{ id: 'parallel', charite_id: PATIENT_UUID, name: 'Max Mustermann' }];
  };
  const { status, body } = await create();
  assert.equal(status, 201);
  assert.equal(body.patientId, 'parallel');
});

test('a patient number maps to a stable UUID', () => {
  assert.equal(toChariteId(PATIENT_SYSTEM, PATIENT_UUID.toUpperCase()), PATIENT_UUID);
  // Computed with Python's uuid.uuid5. A change here would detach existing patients.
  assert.equal(toChariteId(PATIENT_SYSTEM, '900001'), 'f8458564-af7b-52eb-9765-47a96f8985c1');
});

test('FHIR errors answer 502 and never fall back to the mock list', async () => {
  const answers: [number, unknown][] = [
    [401, {}], [403, {}], [404, {}], [500, 'Max Mustermann C-123456'],
    [200, '<html>Max Mustermann C-123456</html>'], [200, 'null'], [200, { resourceType: 'OperationOutcome' }],
  ];
  for (const [status, body] of answers) {
    answerFhir = (_req, res) => json(res, status, body);
    assert.equal((await lookup()).status, 502, String(status));
    assert.equal((await create()).status, 502, String(status));
  }
  answerFhir = (req) => req.socket.destroy();
  assert.equal((await lookup()).status, 502);
  answerFhir = (_req, res) => res.writeHead(302, { location: '/login' }).end();
  assert.equal((await lookup()).status, 502);
  assert.equal(dbWrites.length, 0);
});

test('a FHIR server that does not finish in time answers 504', async () => {
  answerFhir = () => undefined;
  assert.equal((await lookup()).status, 504);
  answerFhir = (_req, res) => {
    res.writeHead(200, { 'content-type': 'application/json' });
    res.write('{"resourceType":');
  };
  assert.equal((await lookup()).status, 504);
});

test('case numbers, names and FHIR or database responses are not logged', async () => {
  await lookup();
  await create();
  answerFhir = (_req, res) => json(res, 200, 'Max Mustermann C-123456');
  await lookup();
  answerWith(patient(), encounter({ identifier: [] }));
  await lookup();
  // db_lord answers 409 and quotes the patient, and the patient is not found afterwards.
  answerWith(patient(), encounter());
  patients = [{ id: 'x', charite_id: PATIENT_UUID }];
  const realFind = patients.filter;
  patients.filter = (() => []) as typeof patients.filter;
  assert.equal((await create()).status, 500);
  patients.filter = realFind;
  const output = logs.join('\n');
  assert.match(output, /FHIR_BAD_RESPONSE/);
  assert.match(output, /"databaseStatus":409/);
  assert.doesNotMatch(output, /C-123456|Muster|Max|1980|a1b2c3d4/);
});

test('the login is sent as HTTP Basic auth', async () => {
  const client = new FhirClient({
    baseUrl: `${fhirUrl}/fhir`,
    timeoutMs: 1000,
    credentials: { username: 'reader', password: 'pässword:1' },
  });
  await client.searchEncountersByIdentifier(CASE_SYSTEM, 'C-123456');
  const [scheme, value] = fhirSeen[0].headers.authorization!.split(' ');
  assert.equal(scheme, 'Basic');
  assert.equal(Buffer.from(value, 'base64').toString('utf8'), 'reader:pässword:1');
});

const startConfig = (changes: Record<string, string>) =>
  spawnSync(process.execPath, ['--import', 'tsx', '-e', "import('./src/config.ts')"], {
    env: { ...process.env, ...changes },
    encoding: 'utf8',
  });
const production = {
  NODE_ENV: 'production', BACKEND_URL: 'https://api.example.test',
  FRONTEND_REDIRECT_URL: 'https://app.example.test', FRONTEND_ORIGINS: 'https://app.example.test',
  DATABASE_API_URL: 'https://authority.example.test',
};
for (const [name, changes, error] of [
  ['mock in production', { ...production, HOSPITAL_CASE_SOURCE: 'mock' }, /Production requires HOSPITAL_CASE_SOURCE=fhir/],
  ['no source in production', { ...production, HOSPITAL_CASE_SOURCE: '' }, /Production requires HOSPITAL_CASE_SOURCE=fhir/],
  ['an unknown source', { HOSPITAL_CASE_SOURCE: 'hl7' }, /must be one of: mock, fhir/],
  ['mock patients with FHIR cases', { USE_MOCK_DATA: 'true' }, /requires USE_MOCK_DATA=false/],
  ['a login over HTTP', { FHIR_USERNAME: 'reader', FHIR_PASSWORD: 'secret-value' }, /require an HTTPS FHIR_BASE_URL/],
  ['a user without a password', { FHIR_BASE_URL: 'https://fhir.example.test', FHIR_USERNAME: 'reader' }, /must be set together/],
  ['a login inside the URL', { FHIR_BASE_URL: 'https://a:b@fhir.example.test' }, /without credentials/],
  ['a missing identifier system', { FHIR_PATIENT_ID_SYSTEM: '' }, /FHIR_PATIENT_ID_SYSTEM is required/],
] as [string, Record<string, string>, RegExp][]) {
  test(`the configuration refuses ${name}`, () => {
    const result = startConfig(changes);
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, error);
    assert.doesNotMatch(result.stderr, /secret-value/);
  });
}

test('the configuration accepts a login over HTTPS in production', () => {
  const result = startConfig({
    ...production, FHIR_BASE_URL: 'https://fhir.example.test/fhir', FHIR_USERNAME: 'reader', FHIR_PASSWORD: 'secret-value',
  });
  assert.equal(result.status, 0, result.stderr);
});

test('mock stays the default outside production', () => {
  const result = startConfig({ HOSPITAL_CASE_SOURCE: '', FHIR_BASE_URL: '' });
  assert.equal(result.status, 0, result.stderr);
});

test('the eleventh different number answers 429 in search and create, without a lookup', async () => {
  answerWith();
  // Numbers that do not exist count too.
  for (let i = 0; i < 10; i++) assert.equal((await lookup(`T-${i}`)).status, 404);
  fhirSeen = [];
  const res = await fetch(`${base}/api/hospital/cases/T-10`);
  assert.equal(res.status, 429);
  assert.equal(res.headers.get('retry-after'), '1234');
  const body = (await res.json()) as Json;
  assert.equal(body.code, 'HOSPITAL_CASE_LIMIT');
  assert.equal(body.retryAfterSeconds, 1234);
  assert.equal((await create('T-10')).status, 429);
  assert.equal(fhirSeen.length, 0);
  assert.equal(dbWrites.length, 0);

  assert.equal((await lookup('T-0')).status, 404, 'a number already looked up stays available');
  userId = 'user-2';
  assert.equal((await lookup('T-10')).status, 404, 'other users are not affected');
});

test('searching and then creating the same case counts once, and only digests are sent', async () => {
  assert.equal((await lookup(' C-123456 ')).status, 200);
  assert.equal((await create()).status, 201);
  assert.equal(limitSeen.length, 2);
  assert.deepEqual(limitSeen[0], limitSeen[1]);
  for (const value of Object.values(limitSeen[0])) assert.match(String(value), /^[0-9a-f]{64}$/);
  assert.deepEqual(Object.keys(limitSeen[0]).sort(), ['case_hash', 'user_hash']);
});

test('if the limit cannot be checked, nothing is looked up', async () => {
  const failures: ((res: http.ServerResponse) => void)[] = [
    (res) => json(res, 500, {}),
    (res) => json(res, 404, {}),
    (res) => json(res, 200, {}),
    (res) => json(res, 200, 'null'),
    (res) => res.destroy(),
  ];
  for (const failure of failures) {
    answerLimit = failure;
    assert.equal((await lookup()).status, 503);
    assert.equal((await create()).status, 503);
  }
  answerLimit = undefined;
  userId = '';
  assert.equal((await lookup()).status, 503);
  assert.equal(fhirSeen.length, 0);
  assert.equal(dbWrites.length, 0);
});

test('invalid numbers do not use up the limit', async () => {
  assert.equal((await lookup('C-1,C-2')).status, 400);
  assert.equal(limitSeen.length, 0);
});

test('patient_grants mode denies unauthorized existing patients and auto-grants newly enrolled patients', async () => {
  accessResponse = { mode: 'patient_grants', unrestricted: false, patient_ids: [] };

  // Existing patient without grant is denied on both lookup and create
  patients = [{ id: 'existing-patient', charite_id: PATIENT_UUID, name: 'Max Mustermann' }];
  cases = [{ id: 'existing-case', patient_id: 'existing-patient', status: 'PLANNED' }];

  const deniedLookup = await lookup();
  assert.equal(deniedLookup.status, 403);
  assert.equal(deniedLookup.body.code, 'PATIENT_ACCESS_DENIED');

  const deniedCreate = await create();
  assert.equal(deniedCreate.status, 403);
  assert.equal(deniedCreate.body.code, 'PATIENT_ACCESS_DENIED');
  assert.equal(deniedCreate.body.caseToken, undefined);
  assert.equal(dbWrites.length, 0);

  // Brand-new patient created by a restricted practitioner gets an automatic direct patient grant
  patients = [];
  cases = [];
  const created = await create();
  assert.equal(created.status, 201);
  assert.equal(createdGrants.length, 1);
  assert.deepEqual(createdGrants[0], {
    user_id: 'user-1',
    patient_id: created.body.patientId,
    granted_by: 'user-1',
    expires_at: null,
  });
});
