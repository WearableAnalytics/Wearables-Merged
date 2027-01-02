import assert from 'node:assert/strict';
import { test } from 'node:test';
import { spawnSync } from 'node:child_process';
import {
  authorizeSession,
  authorizePatientAccess,
  fetchUserPatientAccess,
  validateDatasourceQueryPayload,
} from '../src/jwtProxy.js';
import type { IncomingMessage } from 'node:http';
const originalFetch = globalThis.fetch;
test('private HTTP authority is limited to explicit development mode', () => {
  for (const [environment, allowed] of [['development', true], ['production', false], ['', false]] as const) {
    const result = spawnSync(globalThis.process.execPath,
      ['--import', 'tsx', '-e', "import('./src/config.ts')"],
      { env: { ...globalThis.process.env, NODE_ENV: environment, AUTH_API_URL: 'http://wearables-bff:3001/api/me' }, encoding: 'utf8' });
    assert.equal(result.status === 0, allowed);
    if (!allowed) assert.match(result.stderr, /AUTH_API_URL/);
  }
});
const config = {
  appJwtSecret: 'synthetic-cookie-key',
  authApiUrl: 'http://127.0.0.1:5198/api/me',
};
const request = () =>
  ({ headers: { cookie: 'jwt=synthetic-session' } }) as IncomingMessage;
for (const [name, user, allowed] of [
  [
    'practitioner',
    {
      id: 'staff',
      email: 'staff@example.test',
      status: 'approved',
      isAdmin: false,
      roles: ['practitioner'],
    },
    true,
  ],
  [
    'admin',
    {
      id: 'admin',
      email: 'admin@example.test',
      status: 'approved',
      isAdmin: true,
      roles: [],
    },
    true,
  ],
  [
    'researcher',
    {
      id: 'staff',
      email: 'staff@example.test',
      status: 'approved',
      isAdmin: false,
      roles: ['researcher'],
    },
    false,
  ],
  [
    'denied',
    {
      id: 'staff',
      email: 'staff@example.test',
      status: 'denied',
      isAdmin: true,
      roles: [],
    },
    false,
  ],
  [
    'malformed roles',
    {
      id: 'staff',
      email: 'staff@example.test',
      status: 'approved',
      isAdmin: false,
      roles: 'practitioner',
    },
    false,
  ],
] as const) {
  test(`Grafana uses current account authority: ${name}`, async () => {
    globalThis.fetch = async () => Response.json({ success: true, user });
    try {
      assert.equal(Boolean(await authorizeSession(request(), config)), allowed);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
}
test('Grafana rechecks revoked authority and fails closed on an outage', async () => {
  const req = request();
  try {
    globalThis.fetch = async () =>
      Response.json({
        success: true,
        user: {
          id: 'staff',
          email: 'staff@example.test',
          status: 'approved',
          roles: ['practitioner'],
        },
      });
    assert.ok(await authorizeSession(req, config));
    globalThis.fetch = async () => new Response('', { status: 401 });
    assert.equal(await authorizeSession(req, config), null);
    globalThis.fetch = async () => {
      throw new Error('Synthetic authority outage');
    };
    assert.equal(await authorizeSession(req, config), null);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('Grafana WebSocket upgrades require current authority and close after revocation', async () => {
  const http = await import('node:http');
  const crypto = await import('node:crypto');
  const { spawn } = await import('node:child_process');
  let allowed = true;
  let upgrades = 0;
  const auth = http.createServer((_req, res) => {
    res.setHeader('Content-Type', 'application/json');
    res.statusCode = allowed ? 200 : 401;
    res.end(JSON.stringify({ success: true, user: { id: 'staff', email: 'staff@example.test', status: 'approved', roles: ['practitioner'] } }));
  });
  const { privateKey, publicKey } = crypto.generateKeyPairSync('rsa', { modulusLength: 2048 });
  let upstreamSocket;
  const upstream = http.createServer();
  upstream.on('upgrade', (req, socket) => {
    upgrades++;
    upstreamSocket = socket;
    assert.equal(req.headers.cookie, undefined);
    assert.equal(req.headers['x-grafana-user'], undefined);
    const { default: jwt } = requireJwt;
    const assertion = jwt.verify(req.headers['x-jwt-assertion'] as string, publicKey, { algorithms: ['RS256'], issuer: 'wearables-grafana-proxy', audience: 'grafana' });
    assert.equal(assertion.role, 'Viewer');
    assert.equal(assertion.staff_id, 'staff');
    const accept = crypto.createHash('sha1').update(req.headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n');
    upstreamSocket = socket;
  });
  const requireJwt = await import('jsonwebtoken');
  const listen = server => new Promise<number>(resolve => server.listen(0, '127.0.0.1', () => resolve(server.address().port)));
  const authPort = await listen(auth), upstreamPort = await listen(upstream);
  const reserve = http.createServer(); const port = await listen(reserve); await new Promise<void>(resolve => reserve.close(() => resolve()));
  const process = spawn(globalThis.process.execPath, ['--import', 'tsx', 'src/server.ts'], { env: { ...globalThis.process.env, NODE_ENV: 'development', PORT: String(port), AUTH_API_URL: `http://127.0.0.1:${authPort}/api/me`, GRAFANA_BASE_URL: `http://127.0.0.1:${upstreamPort}`, APP_JWT_SECRET: 'synthetic-graphana-case-token-key-32', GRAFANA_JWT_PRIVATE_KEY: privateKey.export({ type: 'pkcs8', format: 'pem' }).toString() }, stdio: 'ignore' });
  let clientSocket;
  try {
    for (let n = 0; n < 100; n++) {
      try { if ((await originalFetch(`http://127.0.0.1:${port}/health`)).ok) break; } catch {}
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    clientSocket = await new Promise<import('node:stream').Duplex>((resolve, reject) => {
      const request = http.request({ hostname: '127.0.0.1', port, path: '/grafana-proxy/api/live/ws', headers: { Cookie: 'jwt=synthetic-session', 'X-Grafana-User': 'untrusted', Upgrade: 'websocket', Connection: 'Upgrade', 'Sec-WebSocket-Version': '13', 'Sec-WebSocket-Key': crypto.randomBytes(16).toString('base64') } });
      request.setTimeout(3000, () => request.destroy(new Error('WebSocket handshake timeout')));
      request.on('upgrade', (_res, socket) => resolve(socket)); request.on('error', reject); request.end();
    });
    assert.equal(upgrades, 1);
    allowed = false;
    await Promise.race([new Promise(resolve => clientSocket.once('close', resolve)), new Promise((_, reject) => setTimeout(() => reject(new Error('Revoked WebSocket stayed open')), 8000))]);
  } finally {
    clientSocket?.destroy(); upstreamSocket?.destroy(); process.kill('SIGTERM');
    auth.closeAllConnections(); upstream.closeAllConnections();
    await Promise.all([new Promise<void>(resolve => auth.close(() => resolve())), new Promise<void>(resolve => upstream.close(() => resolve()))]);
  }
});

test('production authority HTTP requires an explicit flag and a Kubernetes service name', async () => {
  const {spawnSync}=await import('node:child_process');
  for(const [url,flag,accepted] of [
    ['http://wearables-bff.wearables-bff.svc.cluster.local:3001/api/me','true',true],
    ['http://wearables-bff.wearables-bff.svc.cluster.local:3001/api/me','false',false],
    ['http://public.example.test/api/me','true',false],
    ['http://wearables-bff.wearables-bff.svc.cluster.local.attacker.test/api/me','true',false],
  ]) {
    const result=spawnSync(process.execPath,['--import','tsx','--input-type=module','-e',"await import('./src/config.ts')"],
      {env:{...process.env,NODE_ENV:'production',AUTH_API_URL:String(url),ALLOW_PRIVATE_AUTHORITY_HTTP:String(flag)},encoding:'utf8'});
    assert.equal(result.status===0,accepted,String(url));
  }
});

test('Grafana proxy patient access checks fail closed and validate non-ClickHouse queries', async () => {
  const allowed = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
  const denied = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

  try {
    globalThis.fetch = async (target) => {
      const url = String(target);
      if (url.endsWith(`/api/access/patients/${allowed}`)) {
        return Response.json({ allowed: true, mode: 'patient_grants', unrestricted: false });
      }
      if (url.endsWith(`/api/access/patients/${denied}`)) {
        return new Response(JSON.stringify({ code: 'PATIENT_ACCESS_DENIED' }), { status: 403 });
      }
      if (url.endsWith('/api/access/me')) {
        return Response.json({
          mode: 'patient_grants',
          unrestricted: false,
          patientIds: [allowed.toUpperCase()],
        });
      }
      throw new Error(`Unexpected URL: ${url}`);
    };

    assert.equal(await authorizePatientAccess(request(), allowed, config), true);
    assert.equal(await authorizePatientAccess(request(), denied, config), false);

    const access = await fetchUserPatientAccess(request(), config);
    assert.ok(access);
    assert.equal(access.unrestricted, false);
    assert.equal(access.patientIds.has(allowed), true);

    // Allowlisted ClickHouse datasource UID allowed
    assert.equal(
      validateDatasourceQueryPayload(
        Buffer.from(
          JSON.stringify({
            queries: [
              {
                datasource: { uid: 'wearables-telemetry', type: 'grafana-clickhouse-datasource' },
                rawSql: 'SELECT 1',
              },
            ],
          }),
        ),
        access,
      ),
      true,
    );

    // ClickHouse type with non-ClickHouse UID, missing UID, or datasourceId override rejected
    for (const spoofedQuery of [
      {
        datasource: { uid: 'influxdb-ml', type: 'grafana-clickhouse-datasource' },
        rawSql: 'SELECT 1',
      },
      {
        datasource: { type: 'grafana-clickhouse-datasource' },
        rawSql: 'SELECT 1',
      },
      {
        datasourceId: 2,
        datasource: { uid: 'wearables-telemetry', type: 'grafana-clickhouse-datasource' },
        rawSql: 'SELECT 1',
      },
    ]) {
      assert.equal(
        validateDatasourceQueryPayload(
          Buffer.from(JSON.stringify({ queries: [spoofedQuery] })),
          access,
        ),
        false,
        JSON.stringify(spoofedQuery),
      );
    }

    // InfluxDB query scoped strictly to granted UUID allowed
    assert.equal(
      validateDatasourceQueryPayload(
        Buffer.from(
          JSON.stringify({
            queries: [
              {
                datasource: { type: 'influxdb' },
                query: `from(bucket: "wearables") |> filter(fn: (r) => r["device-id"] == "${allowed}")`,
              },
            ],
          }),
        ),
        access,
      ),
      true,
    );

    // InfluxDB query targeting unauthorized UUID, wildcard, or negation rejected
    for (const badQuery of [
      `from(bucket: "wearables") |> filter(fn: (r) => r["device-id"] == "${denied}")`,
      'from(bucket: "wearables") |> range(start: -24h)',
      `from(bucket: "wearables") |> filter(fn: (r) => r["device-id"] != "${allowed}")`,
      `from(bucket: "wearables") |> filter(fn: (r) => r["device-id"] =~ /${allowed}|.*/)`,
    ]) {
      assert.equal(
        validateDatasourceQueryPayload(
          Buffer.from(
            JSON.stringify({
              queries: [{ datasource: { type: 'influxdb' }, query: badQuery }],
            }),
          ),
          access,
        ),
        false,
        badQuery,
      );
    }

    // Authority outage fails closed
    globalThis.fetch = async () => {
      throw new Error('BFF unreachable');
    };
    assert.equal(await authorizePatientAccess(request(), allowed, config), false);
    assert.equal(await fetchUserPatientAccess(request(), config), null);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
