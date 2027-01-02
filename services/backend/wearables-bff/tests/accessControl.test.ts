import assert from 'node:assert/strict';
import { once } from 'node:events';
import test from 'node:test';
import express from 'express';
import jwt from 'jsonwebtoken';

process.env.NODE_ENV ??= 'development';
process.env.PORT ??= '3001';
process.env.API_PREFIX ??= '/api';
process.env.USE_MOCK_DATA ??= 'false';
process.env.LOG_LEVEL ??= 'error';
process.env.BACKEND_URL ??= 'http://127.0.0.1:3001';
process.env.FRONTEND_REDIRECT_URL ??= 'http://127.0.0.1:5173';
process.env.FRONTEND_ORIGINS ??= 'http://127.0.0.1:5173';
process.env.DATABASE_API_URL ??= 'http://127.0.0.1:8000';
process.env.DATABASE_API_TIMEOUT ??= '5000';
process.env.CONTROL_WRITE_TOKEN ??= 'test-control-write-token-32-characters';
process.env.API_TOKEN_SERVICE_TOKEN ??= 'test-api-token-service-token-32-chars';
process.env.DATABASE_OPERATOR_TOKEN ??= 'test-db-operator-token-32-characters';
process.env.JWT_SECRET ??= 'test-jwt-secret-that-is-at-least-32-chars-long';
process.env.MAGIC_LINK_EXPIRY_SECONDS ??= '900';
process.env.AUTH_SESSION_EXPIRY_SECONDS ??= '3600';
process.env.TOKEN_ISSUER ??= 'wearables-bff';
process.env.EXTRACTION_API_URL ??= 'http://extraction.test.invalid';

const originalFetch = globalThis.fetch;

const makeSessionCookie = (userId: string, email: string) =>
  jwt.sign(
    {
      type: 'web-session',
      auth_method: 'email-link-v1',
      userId,
      email,
      sessionVersion: 1,
    },
    process.env.JWT_SECRET!,
    {
      algorithm: 'HS256',
      issuer: process.env.TOKEN_ISSUER,
      audience: 'wearables-web',
      subject: userId,
      expiresIn: 600,
    },
  );

test('admin users always have unrestricted patient access without querying control API', async () => {
  const { getUserPatientAccess, canAccessPatient } = await import('../src/services/accessControl.js');
  let called = false;
  globalThis.fetch = async () => {
    called = true;
    throw new Error('should not be called for admin');
  };
  try {
    const access = await getUserPatientAccess({
      userId: '11111111-1111-1111-1111-111111111111',
      sessionVersion: 1,
      email: 'admin@example.org',
      isAdmin: true,
      roles: [],
    });
    assert.equal(called, false);
    assert.equal(access.unrestricted, true);
    assert.equal(canAccessPatient(access, '22222222-2222-2222-2222-222222222222'), true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('patient_grants mode restricts staff strictly to granted patient IDs (case-insensitive)', async () => {
  const { getUserPatientAccess, canAccessPatient } = await import('../src/services/accessControl.js');
  const allowedPatient = 'AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA';
  const deniedPatient = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

  globalThis.fetch = async () =>
    Response.json({
      mode: 'patient_grants',
      unrestricted: false,
      patient_ids: [allowedPatient],
    });
  try {
    const access = await getUserPatientAccess({
      userId: '33333333-3333-3333-3333-333333333333',
      sessionVersion: 1,
      email: 'doc@example.org',
      isAdmin: false,
      roles: ['practitioner'],
    });
    assert.equal(access.mode, 'patient_grants');
    assert.equal(access.unrestricted, false);
    assert.equal(canAccessPatient(access, allowedPatient.toLowerCase()), true);
    assert.equal(canAccessPatient(access, allowedPatient.toUpperCase()), true);
    assert.equal(canAccessPatient(access, '  AaAaAaAa-aaaa-AAAA-aaaa-aaaaaaaaaaaa  '), true);
    assert.equal(canAccessPatient(access, deniedPatient), false);
    assert.equal(canAccessPatient(access, null), false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('approved_staff mode grants unrestricted access to approved non-admin staff', async () => {
  const { getUserPatientAccess, canAccessPatient } = await import('../src/services/accessControl.js');
  globalThis.fetch = async () =>
    Response.json({
      mode: 'approved_staff',
      unrestricted: true,
      patient_ids: [],
    });
  try {
    const access = await getUserPatientAccess({
      userId: '44444444-4444-4444-4444-444444444444',
      sessionVersion: 1,
      email: 'nurse@example.org',
      isAdmin: false,
      roles: ['practitioner'],
    });
    assert.equal(access.mode, 'approved_staff');
    assert.equal(access.unrestricted, true);
    assert.equal(canAccessPatient(access, 'cccccccc-cccc-cccc-cccc-cccccccccccc'), true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('extraction enforces snake_case patient_id, allows metadata paths, and supports personal API tokens', async () => {
  const { default: extractionRouter } = await import('../src/api/routes/extraction.js');
  const app = express();
  app.use('/api/extraction', extractionRouter);
  const server = app.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const address = server.address();
  assert.ok(address && typeof address !== 'string');
  const baseUrl = `http://127.0.0.1:${address.port}/api/extraction`;

  const researcherId = '55555555-5555-5555-5555-555555555555';
  const researcherEmail = 'researcher@example.org';
  const allowedPatient = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
  const deniedPatient = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
  const researcherDto = {
    id: researcherId,
    email: researcherEmail,
    name: 'Researcher',
    is_admin: false,
    roles: ['researcher'],
    status: 'approved',
    auth_version: 1,
    revision: 1,
    request_state: {},
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };

  const forwardedUrls: string[] = [];
  globalThis.fetch = async (target, _init) => {
    const urlStr = String(target);
    if (urlStr.includes('/api-tokens/verify')) {
      return Response.json({
        id: 'tok-1',
        token_hint: '1234',
        owner_email: researcherEmail,
        name: 'Export script',
        created_at: '2026-01-01T00:00:00Z',
        last_used_at: null,
        revoked_at: null,
        revoked_by: null,
      });
    }
    if (urlStr.includes(`/control/users/${researcherId}`)) {
      return Response.json(researcherDto);
    }
    if (urlStr.includes('/control/users?')) {
      return Response.json({ items: [researcherDto], next_cursor: null });
    }
    if (urlStr.includes(`/control/access/users/${researcherId}/patients`)) {
      return Response.json({
        mode: 'patient_grants',
        unrestricted: false,
        patient_ids: [allowedPatient],
      });
    }
    if (urlStr.startsWith(process.env.EXTRACTION_API_URL!)) {
      forwardedUrls.push(urlStr);
      return Response.json({ ok: true });
    }
    throw new Error(`Unexpected fetch URL: ${urlStr}`);
  };

  const sessionHeaders = { cookie: `jwt=${makeSessionCookie(researcherId, researcherEmail)}` };
  const tokenHeaders = { authorization: 'Bearer wrt_synthetic_personal_token_value' };

  try {
    // CamelCase patientId must be rejected in patient_grants mode (prevents bulk export IDOR)
    const camelRes = await originalFetch(
      `${baseUrl}/v1/measurements/export.csv?patientId=${allowedPatient}`,
      { headers: sessionHeaders },
    );
    assert.equal(camelRes.status, 403);
    assert.equal((await camelRes.json()).code, 'PATIENT_ACCESS_RESTRICTED');
    assert.equal(forwardedUrls.length, 0);

    // Duplicate patient_id params (HPP) must be rejected
    const hppRes = await originalFetch(
      `${baseUrl}/v1/measurements/export.csv?patient_id=${allowedPatient}&patient_id=${deniedPatient}`,
      { headers: sessionHeaders },
    );
    assert.equal(hppRes.status, 400);
    assert.equal(forwardedUrls.length, 0);

    // Uppercase granted patient_id is accepted and canonicalized lowercase upstream
    const okRes = await originalFetch(
      `${baseUrl}/v1/measurements/export.csv?patient_id=${allowedPatient.toUpperCase()}`,
      { headers: sessionHeaders },
    );
    assert.equal(okRes.status, 200);
    assert.equal(
      forwardedUrls.at(-1),
      `${process.env.EXTRACTION_API_URL}/v1/measurements/export.csv?patient_id=${allowedPatient}`,
    );

    // Non-patient metadata/docs routes are allowlisted in patient_grants mode
    for (const metaPath of ['/v1/measurements/types', '/docs', '/redoc', '/openapi.json', '/health', '/ready']) {
      const metaRes = await originalFetch(`${baseUrl}${metaPath}`, { headers: sessionHeaders });
      assert.equal(metaRes.status, 200, metaPath);
    }

    // Personal API token populates req.user and enforces grants identically
    const tokenOk = await originalFetch(
      `${baseUrl}/v1/measurements?patient_id=${allowedPatient}`,
      { headers: tokenHeaders },
    );
    assert.equal(tokenOk.status, 200);

    const tokenDenied = await originalFetch(
      `${baseUrl}/v1/measurements?patient_id=${deniedPatient}`,
      { headers: tokenHeaders },
    );
    assert.equal(tokenDenied.status, 403);
    assert.equal((await tokenDenied.json()).code, 'PATIENT_ACCESS_DENIED');

    const tokenCamelBlocked = await originalFetch(
      `${baseUrl}/v1/measurements/export.csv?patientId=${allowedPatient}`,
      { headers: tokenHeaders },
    );
    assert.equal(tokenCamelBlocked.status, 403);
  } finally {
    globalThis.fetch = originalFetch;
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

test('access routes validate group updates and grant expiry and expose /access/me + /access/patients/:id', async () => {
  const { default: accessRouter } = await import('../src/api/routes/access.js');
  const app = express();
  app.use(express.json());
  let currentUser: express.Request['user'];
  app.use((req, _res, next) => {
    req.user = currentUser;
    next();
  });
  app.use('/api', accessRouter);
  const server = app.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const address = server.address();
  assert.ok(address && typeof address !== 'string');
  const baseUrl = `http://127.0.0.1:${address.port}/api`;

  const adminId = '11111111-1111-1111-1111-111111111111';
  const staffId = '22222222-2222-2222-2222-222222222222';
  const groupId = '33333333-3333-3333-3333-333333333333';
  const patientId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
  const deniedPatientId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

  const controlCalls: string[] = [];
  globalThis.fetch = async (target, init) => {
    const urlStr = String(target);
    controlCalls.push(`${init?.method ?? 'GET'} ${urlStr}`);
    if (urlStr.includes(`/control/access/users/${staffId}/patients`)) {
      return Response.json({ mode: 'patient_grants', unrestricted: false, patient_ids: [patientId] });
    }
    if (urlStr.includes('/control/access/grants')) {
      return Response.json({ ok: true }, { status: 201 });
    }
    if (urlStr.includes(`/control/access/groups/${groupId}`)) {
      return Response.json({ id: groupId, name: 'Renamed' });
    }
    throw new Error(`Unexpected fetch: ${urlStr}`);
  };

  try {
    currentUser = {
      userId: staffId,
      email: 'staff@example.org',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'approved',
      sessionVersion: 1,
    };

    const meRes = await originalFetch(`${baseUrl}/access/me`);
    assert.equal(meRes.status, 200);
    assert.deepEqual(await meRes.json(), {
      mode: 'patient_grants',
      unrestricted: false,
      patientIds: [patientId],
    });

    const allowedRes = await originalFetch(`${baseUrl}/access/patients/${patientId.toUpperCase()}`);
    assert.equal(allowedRes.status, 200);
    assert.equal((await allowedRes.json()).allowed, true);

    const deniedRes = await originalFetch(`${baseUrl}/access/patients/${deniedPatientId}`);
    assert.equal(deniedRes.status, 403);

    // Non-admin blocked from admin endpoints without extra authenticate fetch
    const nonAdminRes = await originalFetch(`${baseUrl}/admin/access/groups/${groupId}`, {
      method: 'PATCH',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name: 'X' }),
    });
    assert.equal(nonAdminRes.status, 403);

    currentUser = {
      userId: adminId,
      email: 'admin@example.org',
      isAdmin: true,
      roles: [],
      status: 'approved',
      sessionVersion: 1,
    };

    // Empty body and empty name rejected on PATCH /admin/access/groups/:groupId
    assert.equal(
      (
        await originalFetch(`${baseUrl}/admin/access/groups/${groupId}`, {
          method: 'PATCH',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({}),
        })
      ).status,
      400,
    );
    assert.equal(
      (
        await originalFetch(`${baseUrl}/admin/access/groups/${groupId}`, {
          method: 'PATCH',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ name: '   ' }),
        })
      ).status,
      400,
    );

    // Invalid and past expiresAt rejected on POST /admin/access/grants
    for (const expiresAt of ['not-a-date', '2020-01-01T00:00:00Z']) {
      const badGrant = await originalFetch(`${baseUrl}/admin/access/grants`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ userId: staffId, patientId, expiresAt }),
      });
      assert.equal(badGrant.status, 400, expiresAt);
    }

    // Future expiresAt succeeds and does not perform duplicate /control/users lookup
    const futureIso = new Date(Date.now() + 86_400_000).toISOString();
    const okGrant = await originalFetch(`${baseUrl}/admin/access/grants`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ userId: staffId, patientId, expiresAt: futureIso }),
    });
    assert.equal(okGrant.status, 201);
    assert.equal(
      controlCalls.some((c) => c.includes('/control/users/')),
      false,
    );
  } finally {
    globalThis.fetch = originalFetch;
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});
