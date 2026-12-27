// Local stand-in for db_lord's /control API, enough to sign in to the BFF without db_lord:
// every email is an approved practitioner. Loopback only; never deploy it.
//   node dev/control-stub.mjs [port]   (default 8090; the BFF's DATABASE_API_URL points here)
import { createServer } from 'node:http';

const port = Number(process.argv[2] ?? 8090);
const stamp = '2026-01-01T00:00:00Z';

const user = (email, admin = false) => ({
  id: `dev-${Buffer.from(email).toString('hex').slice(0, 24)}`,
  email,
  name: email.split('@')[0],
  is_admin: admin,
  roles: admin ? [] : ['practitioner'],
  status: 'approved',
  auth_version: 1,
  revision: 1,
  request_state: {},
  created_at: stamp,
  updated_at: stamp,
  approved_at: stamp,
});

const send = (res, status, body) => {
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end(JSON.stringify(body));
};

const readJson = async (req) => {
  let raw = '';
  for await (const chunk of req) raw += chunk;
  return raw ? JSON.parse(raw) : {};
};

const ids = new Map(); // id -> email, so a session can be read back by user id

createServer(async (req, res) => {
  const url = new URL(req.url, 'http://stub');
  const remember = (u) => (ids.set(u.id, u.email), u);
  if (req.method === 'GET' && url.pathname === '/control/users') {
    const email = url.searchParams.get('email');
    return send(res, 200, { items: email ? [remember(user(email))] : [], next_cursor: null });
  }
  if (req.method === 'GET' && url.pathname.startsWith('/control/users/')) {
    const email = ids.get(decodeURIComponent(url.pathname.split('/').pop()));
    return email ? send(res, 200, user(email)) : send(res, 404, { detail: 'unknown user' });
  }
  if (req.method === 'POST' && url.pathname === '/control/users/bootstrap') {
    const { email } = await readJson(req);
    return send(res, 200, remember(user(email, true)));
  }
  if (
    req.method === 'POST' &&
    ['/control/auth-attempts', '/control/hospital-case-lookups'].includes(url.pathname)
  ) {
    return send(res, 200, { allowed: true, retry_after: 0 });
  }
  send(res, 404, { detail: `${req.method} ${url.pathname} is not in the stub` });
}).listen(port, '127.0.0.1', () => console.log(`control stub on http://127.0.0.1:${port}/control`));
