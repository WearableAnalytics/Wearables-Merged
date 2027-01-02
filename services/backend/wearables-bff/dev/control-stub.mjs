// Local stand-in for db_lord's /control API, enough to sign in to the BFF without db_lord:
// every email is an approved practitioner. Loopback only; never deploy it.
//   node dev/control-stub.mjs [port]   (default 8090; the BFF's DATABASE_API_URL points here)
import { randomUUID } from 'node:crypto';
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
let accessMode = 'approved_staff';
let policyUpdatedAt = stamp;
let policyUpdatedBy = null;
const grants = new Map(); // ${userId}:${patientId} -> grant record
const groups = new Map(); // groupId -> { id, name, description, created_at, updated_at, memberIds: Set, patientIds: Set }

const serializeGroup = (g) => ({
  id: g.id,
  name: g.name,
  description: g.description,
  created_at: g.created_at,
  members: Array.from(g.memberIds).map((id) => ({
    user_id: id,
    email: ids.get(id) ?? `${id}@stub.local`,
    name: (ids.get(id) ?? id).split('@')[0],
    status: 'approved',
    is_admin: false,
    roles: ['practitioner'],
    added_at: g.created_at,
  })),
  patients: Array.from(g.patientIds).map((id) => ({
    patient_id: id,
    name: id,
    added_at: g.created_at,
  })),
});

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
  const deleteUserMatch = url.pathname.match(/^\/control\/users\/([^/]+)\/delete$/);
  if (req.method === 'POST' && deleteUserMatch) {
    ids.delete(decodeURIComponent(deleteUserMatch[1]));
    return send(res, 200, { ok: true });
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

  // In-memory /control/access/* stubs for local non-admin development
  if (req.method === 'GET' && url.pathname === '/control/access/policy') {
    return send(res, 200, { mode: accessMode, updated_at: policyUpdatedAt, updated_by: policyUpdatedBy });
  }
  if (req.method === 'PUT' && url.pathname === '/control/access/policy') {
    const body = await readJson(req);
    if (body.mode !== 'approved_staff' && body.mode !== 'patient_grants') {
      return send(res, 400, { detail: 'Invalid mode' });
    }
    accessMode = body.mode;
    policyUpdatedAt = new Date().toISOString();
    policyUpdatedBy = body.actor_id ?? null;
    return send(res, 200, { mode: accessMode, updated_at: policyUpdatedAt, updated_by: policyUpdatedBy });
  }
  const userAccessMatch = url.pathname.match(/^\/control\/access\/users\/([^/]+)\/patients$/);
  if (req.method === 'GET' && userAccessMatch) {
    const userId = decodeURIComponent(userAccessMatch[1]);
    if (accessMode === 'approved_staff') {
      return send(res, 200, { mode: 'approved_staff', unrestricted: true, patient_ids: [] });
    }
    const now = Date.now();
    const allowed = new Set();
    for (const g of grants.values()) {
      if (g.user_id === userId && (!g.expires_at || Date.parse(g.expires_at) > now)) {
        allowed.add(g.patient_id);
      }
    }
    for (const group of groups.values()) {
      if (group.memberIds.has(userId)) {
        for (const pid of group.patientIds) allowed.add(pid);
      }
    }
    return send(res, 200, { mode: 'patient_grants', unrestricted: false, patient_ids: Array.from(allowed) });
  }
  if (req.method === 'GET' && url.pathname === '/control/access/grants') {
    const now = Date.now();
    const list = Array.from(grants.values()).filter((g) => !g.expires_at || Date.parse(g.expires_at) > now);
    return send(res, 200, { grants: list });
  }
  if (req.method === 'POST' && url.pathname === '/control/access/grants') {
    const body = await readJson(req);
    const key = `${body.user_id}:${body.patient_id}`;
    const email = ids.get(body.user_id) ?? `${body.user_id}@stub.local`;
    const record = {
      user_id: body.user_id,
      user_email: email,
      user_name: email.split('@')[0],
      patient_id: body.patient_id,
      patient_name: body.patient_id,
      granted_by: body.granted_by ?? null,
      expires_at: body.expires_at ?? null,
      created_at: new Date().toISOString(),
    };
    grants.set(key, record);
    return send(res, 201, record);
  }
  const deleteGrantMatch = url.pathname.match(/^\/control\/access\/grants\/([^/]+)\/([^/]+)$/);
  if (req.method === 'DELETE' && deleteGrantMatch) {
    grants.delete(`${decodeURIComponent(deleteGrantMatch[1])}:${decodeURIComponent(deleteGrantMatch[2])}`);
    return send(res, 200, { ok: true });
  }
  if (req.method === 'GET' && url.pathname === '/control/access/groups') {
    return send(res, 200, { groups: Array.from(groups.values()).map(serializeGroup) });
  }
  if (req.method === 'POST' && url.pathname === '/control/access/groups') {
    const body = await readJson(req);
    const now = new Date().toISOString();
    const group = {
      id: randomUUID(),
      name: String(body.name ?? '').trim(),
      description: String(body.description ?? '').trim(),
      created_at: now,
      updated_at: now,
      memberIds: new Set(),
      patientIds: new Set(),
    };
    groups.set(group.id, group);
    return send(res, 201, serializeGroup(group));
  }
  const groupMatch = url.pathname.match(/^\/control\/access\/groups\/([^/]+)$/);
  if (groupMatch) {
    const groupId = decodeURIComponent(groupMatch[1]);
    const group = groups.get(groupId);
    if (!group) return send(res, 404, { detail: 'Group not found' });
    if (req.method === 'PATCH') {
      const body = await readJson(req);
      if (typeof body.name === 'string') group.name = body.name.trim();
      if (typeof body.description === 'string') group.description = body.description.trim();
      group.updated_at = new Date().toISOString();
      return send(res, 200, serializeGroup(group));
    }
    if (req.method === 'DELETE') {
      groups.delete(groupId);
      return send(res, 200, { ok: true });
    }
  }
  const groupMembersMatch = url.pathname.match(/^\/control\/access\/groups\/([^/]+)\/members(?:\/([^/]+))?$/);
  if (groupMembersMatch) {
    const group = groups.get(decodeURIComponent(groupMembersMatch[1]));
    if (!group) return send(res, 404, { detail: 'Group not found' });
    if (req.method === 'POST' && !groupMembersMatch[2]) {
      const body = await readJson(req);
      if (body.user_id) group.memberIds.add(String(body.user_id));
      return send(res, 200, { ok: true });
    }
    if (req.method === 'DELETE' && groupMembersMatch[2]) {
      group.memberIds.delete(decodeURIComponent(groupMembersMatch[2]));
      return send(res, 200, { ok: true });
    }
  }
  const groupPatientsMatch = url.pathname.match(/^\/control\/access\/groups\/([^/]+)\/patients(?:\/([^/]+))?$/);
  if (groupPatientsMatch) {
    const group = groups.get(decodeURIComponent(groupPatientsMatch[1]));
    if (!group) return send(res, 404, { detail: 'Group not found' });
    if (req.method === 'POST' && !groupPatientsMatch[2]) {
      const body = await readJson(req);
      if (body.patient_id) group.patientIds.add(String(body.patient_id));
      return send(res, 200, { ok: true });
    }
    if (req.method === 'DELETE' && groupPatientsMatch[2]) {
      group.patientIds.delete(decodeURIComponent(groupPatientsMatch[2]));
      return send(res, 200, { ok: true });
    }
  }

  send(res, 404, { detail: `${req.method} ${url.pathname} is not in the stub` });
}).listen(port, '127.0.0.1', () => console.log(`control stub on http://127.0.0.1:${port}/control`));
