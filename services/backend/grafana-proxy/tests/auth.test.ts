import assert from 'node:assert/strict';
import { test } from 'node:test';
import { spawnSync } from 'node:child_process';
import { authorizeSession } from '../src/jwtProxy.js';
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

test('each Grafana gets the requests of its own dashboards', async () => {
  const http = await import('node:http');
  const crypto = await import('node:crypto');
  const { spawn } = await import('node:child_process');
  const { privateKey } = crypto.generateKeyPairSync('rsa', { modulusLength: 2048 });
  const listen = (server: import('node:http').Server) =>
    new Promise<number>((resolve) => server.listen(0, '127.0.0.1', () => resolve((server.address() as import('node:net').AddressInfo).port)));
  const auth = http.createServer((req, res) => {
    res.setHeader('Content-Type', 'application/json');
    const isAdmin = req.headers.cookie === 'jwt=synthetic-admin';
    res.end(JSON.stringify({ success: true, user: { id: 'staff', email: 'staff@example.test', status: 'approved', isAdmin, roles: ['practitioner'] } }));
  });
  const grafana = (name: string) => http.createServer((req, res) => res.end(`${name} ${req.url}`));
  const influx = grafana('influx'), telemetry = grafana('telemetry');
  const [authPort, influxPort, telemetryPort] = await Promise.all([listen(auth), listen(influx), listen(telemetry)]);
  const reserve = http.createServer(); const port = await listen(reserve); await new Promise((resolve) => reserve.close(resolve));
  const child = spawn(process.execPath, ['--import', 'tsx', 'src/server.ts'], { stdio: 'ignore', env: { ...process.env,
    NODE_ENV: 'development', PORT: String(port), PROXY_PREFIX: '/proxy', AUTH_API_URL: `http://127.0.0.1:${authPort}/api/me`,
    GRAFANA_BASE_URL: `http://127.0.0.1:${influxPort}`, GRAFANA_ALLOWED_DASHBOARD_IDS: 'health', GRAFANA_DASHBOARD_DATASOURCE: 'influx-uid',
    GRAFANA_TELEMETRY_BASE_URL: `http://127.0.0.1:${telemetryPort}`, GRAFANA_TELEMETRY_DASHBOARD_IDS: 'chrono-wear-rhythm',
    GRAFANA_ADMIN_DASHBOARD_IDS: 'plugin-load',
    APP_JWT_SECRET: 'synthetic-graphana-case-token-key-32', GRAFANA_JWT_PRIVATE_KEY: privateKey.export({ type: 'pkcs8', format: 'pem' }).toString() } });
  const get = (path: string, accept = '*/*', session = 'synthetic') =>
    originalFetch(`http://127.0.0.1:${port}/proxy${path}`, { redirect: 'manual', headers: { Cookie: `jwt=${session}`, Accept: accept } });
  try {
    for (let n = 0; n < 100; n++) {
      try { if ((await originalFetch(`http://127.0.0.1:${port}/health`)).ok) break; } catch { /* still starting */ }
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    const target = async (id: string) => (await get(`/embed?deviceId=p1&dashboardUid=${id}`)).headers.get('location') ?? '';
    assert.match(await target('health'), /^\/proxy\/d\/health\/.*var-DS_INFLUXDB=influx-uid/);
    const plugin = await target('chrono-wear-rhythm');
    assert.match(plugin, /^\/proxy\/telemetry\/d\/chrono-wear-rhythm\/.*var-deviceId=p1/);
    assert.doesNotMatch(plugin, /DS_INFLUXDB/);
    assert.equal(await target('other'), '');

    // Requests after loading do not name the dashboard. The path decides.
    assert.equal(await (await get('/api/ds/query')).text(), 'influx /api/ds/query');
    assert.equal(await (await get('/telemetry/api/ds/query')).text(), 'telemetry /proxy/telemetry/api/ds/query');

    // Pages: only the listed dashboards, each in its own Grafana.
    for (const [path, status] of [['/d/health/x', 200], ['/telemetry/d/chrono-wear-rhythm/x', 200], ['/d/chrono-wear-rhythm/x', 403],
      ['/telemetry/d/health/x', 403], ['/telemetry/explore', 403], ['/', 403]] as const)
      assert.equal((await get(path, 'text/html')).status, status, path);

    // A repeated update: only the interval on offer.
    assert.equal(new URL(plugin, 'http://x').searchParams.get('refresh'), null);
    for (const [wish, refresh] of [['30s', '30s'], ['1s', null]] as const) {
      const location = (await get(`/embed?deviceId=p1&dashboardUid=chrono-wear-rhythm&refresh=${wish}`)).headers.get('location')!;
      assert.equal(new URL(location, 'http://x').searchParams.get('refresh'), refresh);
    }

    // The platform's own dashboards: administrators only, without a patient.
    const admin = await get('/embed?dashboardUid=plugin-load&from=now-6h', '*/*', 'synthetic-admin');
    assert.match(admin.headers.get('location') ?? '', /^\/proxy\/telemetry\/d\/plugin-load\/.*from=now-6h/);
    assert.doesNotMatch(admin.headers.get('location') ?? '', /deviceId/);
    assert.equal((await get('/embed?dashboardUid=plugin-load&deviceId=p1')).status, 403);
    for (const path of ['/d/plugin-load/x', '/d/plugin%2Dload/x', '/api/dashboards/uid/plugin-load', '/apis/dashboard.grafana.app/v1/namespaces/default/dashboards/plugin-load/dto']) {
      assert.equal((await get(`/telemetry${path}`)).status, 403, path);
      assert.equal((await get(`/telemetry${path}`, '*/*', 'synthetic-admin')).status, 200, path);
    }
    assert.equal((await get('/telemetry/d/plugin-load/x', 'text/html', 'synthetic-admin')).status, 200);
  } finally {
    child.kill('SIGTERM');
    for (const server of [auth, influx, telemetry]) { server.closeAllConnections(); server.close(); }
  }
});
