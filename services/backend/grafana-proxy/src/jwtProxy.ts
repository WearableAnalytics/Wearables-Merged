import { createProxyMiddleware, RequestHandler } from 'http-proxy-middleware';
import jwt from 'jsonwebtoken';
import type { IncomingMessage } from 'http';

type JwtProxyConfig = {
  proxyPrefix: string;
  grafanaBaseUrl: string;
  grafanaPathPrefix: string;
  grafanaTlsSkipVerify: boolean;
  grafanaJwtHeader: string;
  grafanaJwtIssuer: string;
  grafanaJwtAudience: string;
  grafanaJwtTtlSeconds: number;
  grafanaJwtPrivateKey: string;
  grafanaOrgId: string;
  grafanaJwtIatSkewSeconds: number;
  appJwtSecret: string;
  authApiUrl: string;
};

type HeaderValue = string | string[] | number | undefined;
type SessionJwtPayload = jwt.JwtPayload & {
  userId?: string;
  email?: string;
  name?: string;
  role?: string;
  isAdmin?: boolean;
  roles?: string[];
  status?: string;
};
type SessionUser = {
  userId?: string;
  email?: string;
  name?: string;
  role?: string;
};
export type UserPatientAccess = {
  mode: 'approved_staff' | 'patient_grants';
  unrestricted: boolean;
  patientIds: Set<string>;
};
type SessionConfig = Pick<JwtProxyConfig, 'appJwtSecret' | 'authApiUrl'>;
const currentUsers = new WeakMap<IncomingMessage, SessionUser>();
const bufferedBodies = new WeakMap<IncomingMessage, Buffer>();
let pendingChecks = 0;

export const setBufferedRequestBody = (req: IncomingMessage, body: Buffer): void => {
  bufferedBodies.set(req, body);
};

const UUID_GLOBAL_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
const UNSAFE_TAG_FILTER_RE =
  /(?:device[-_]?id|patient[-_]?id|subject_key)[\s"'`\]\\]*(?:!=|!~|=~)/i;

export const resolveAuthApiBase = (authApiUrl: string): string | null => {
  if (!authApiUrl) return null;
  try {
    const parsed = new URL(authApiUrl);
    parsed.pathname = parsed.pathname.replace(/\/me\/?$/, '');
    parsed.search = '';
    parsed.hash = '';
    return parsed.toString().replace(/\/+$/, '');
  } catch {
    return null;
  }
};

export const fetchUserPatientAccess = async (
  req: IncomingMessage,
  config: SessionConfig,
): Promise<UserPatientAccess | null> => {
  const baseUrl = resolveAuthApiBase(config.authApiUrl);
  if (!req.headers.cookie || !baseUrl || pendingChecks >= 32) return null;
  pendingChecks++;
  try {
    const response = await fetch(`${baseUrl}/access/me`, {
      headers: { Cookie: req.headers.cookie },
      signal: AbortSignal.timeout(5000),
      redirect: 'error',
    });
    if (!response.ok || Number(response.headers.get('content-length') ?? 0) > 262144) {
      return null;
    }
    const data = (await response.json()) as {
      mode?: unknown;
      unrestricted?: unknown;
      patientIds?: unknown;
    };
    if (
      (data?.mode !== 'approved_staff' && data?.mode !== 'patient_grants') ||
      typeof data.unrestricted !== 'boolean'
    ) {
      return null;
    }
    const ids = Array.isArray(data.patientIds)
      ? data.patientIds
          .filter((id): id is string => typeof id === 'string' && id.trim().length > 0)
          .map((id) => id.trim().toLowerCase())
      : [];
    return {
      mode: data.mode,
      unrestricted: data.unrestricted,
      patientIds: new Set(ids),
    };
  } catch {
    return null;
  } finally {
    pendingChecks--;
  }
};

export const authorizePatientAccess = async (
  req: IncomingMessage,
  patientId: string,
  config: SessionConfig,
): Promise<boolean> => {
  const baseUrl = resolveAuthApiBase(config.authApiUrl);
  const trimmed = patientId.trim();
  if (!req.headers.cookie || !baseUrl || !trimmed || pendingChecks >= 32) return false;
  pendingChecks++;
  try {
    const response = await fetch(
      `${baseUrl}/access/patients/${encodeURIComponent(trimmed)}`,
      {
        headers: { Cookie: req.headers.cookie },
        signal: AbortSignal.timeout(5000),
        redirect: 'error',
      },
    );
    if (!response.ok || Number(response.headers.get('content-length') ?? 0) > 16384) {
      return false;
    }
    const data = (await response.json()) as { allowed?: unknown };
    return data?.allowed === true;
  } catch {
    return false;
  } finally {
    pendingChecks--;
  }
};

const DEFAULT_CLICKHOUSE_DATASOURCE_UIDS = new Set(['wearables-telemetry']);

export const validateDatasourceQueryPayload = (
  rawBody: Buffer,
  access: UserPatientAccess,
  allowedClickhouseUids: ReadonlySet<string> = DEFAULT_CLICKHOUSE_DATASOURCE_UIDS,
): boolean => {
  if (access.unrestricted) return true;
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawBody.toString('utf8'));
  } catch {
    return false;
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return false;
  const queries = (parsed as { queries?: unknown }).queries;
  if (!Array.isArray(queries) || queries.length === 0) return false;

  for (const query of queries) {
    if (!query || typeof query !== 'object' || Array.isArray(query)) return false;
    const record = query as Record<string, unknown>;
    const ds =
      record.datasource && typeof record.datasource === 'object'
        ? (record.datasource as Record<string, unknown>)
        : null;
    const dsType = String(ds?.type ?? record.datasourceType ?? '').toLowerCase();
    const dsUid = typeof ds?.uid === 'string' ? ds.uid.trim() : '';
    // Only skip UUID check for allowlisted ClickHouse UIDs with no numeric datasourceId override
    if (
      record.datasourceId === undefined &&
      dsType === 'grafana-clickhouse-datasource' &&
      dsUid.length > 0 &&
      allowedClickhouseUids.has(dsUid)
    ) {
      continue;
    }
    const serialized = JSON.stringify(record);
    if (UNSAFE_TAG_FILTER_RE.test(serialized)) {
      return false;
    }
    const uuids = serialized.match(UUID_GLOBAL_RE) ?? [];
    if (uuids.length === 0) {
      return false;
    }
    if (uuids.some((id) => !access.patientIds.has(id.toLowerCase()))) {
      return false;
    }
  }
  return true;
};

const stripHeader = (
  headers: Record<string, string | string[] | undefined>,
  headerName: string,
): void => {
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === headerName) {
      delete headers[key];
    }
  }
};

const removeFrameAncestors = (
  headers: Record<string, string | string[] | undefined>,
): void => {
  const headerKey = Object.keys(headers).find(
    (key) => key.toLowerCase() === 'content-security-policy',
  );
  if (!headerKey) return;

  const rawValue = headers[headerKey];
  const value = Array.isArray(rawValue) ? rawValue.join('; ') : rawValue;
  if (!value) return;

  const directives = value
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean);
  const filtered = directives.filter(
    (directive) => !directive.toLowerCase().startsWith('frame-ancestors'),
  );

  if (filtered.length === 0) {
    delete headers[headerKey];
    return;
  }

  headers[headerKey] = filtered.join('; ');
};

const buildProxyPath = (path: string, config: JwtProxyConfig): string => {
  const prefix = config.proxyPrefix || '';
  const stripped =
    prefix && path.startsWith(prefix) ? path.slice(prefix.length) : path;
  const normalized = stripped.startsWith('/') ? stripped : `/${stripped}`;
  const base = config.grafanaPathPrefix || '';
  const combined = `${base}${normalized}`;
  return combined === '' ? '/' : combined;
};

const redactHeaderValue = (value: HeaderValue): string | string[] => {
  if (Array.isArray(value)) {
    return value.map(() => '[redacted]');
  }
  return '[redacted]';
};

const sanitizeHeaders = (
  headers: Record<string, HeaderValue>,
  extraRedactions: string[],
): Record<string, string | string[]> => {
  const redactions = new Set(
    [
      'authorization',
      'proxy-authorization',
      'cookie',
      'set-cookie',
      ...extraRedactions,
    ].map((value) => value.toLowerCase()),
  );
  const sanitized: Record<string, string | string[]> = {};
  for (const [key, value] of Object.entries(headers)) {
    if (value === undefined) continue;
    if (redactions.has(key.toLowerCase())) {
      sanitized[key] = redactHeaderValue(value);
      continue;
    }
    if (Array.isArray(value)) {
      sanitized[key] = value.map((item) => String(item));
    } else {
      sanitized[key] = String(value);
    }
  }
  return sanitized;
};

const resolveTargetUrl = (targetPath: string, baseUrl: string): string => {
  try {
    return new URL(targetPath || '/', baseUrl).toString();
  } catch {
    return `${baseUrl}${targetPath}`;
  }
};

const resolveTargetOrigin = (baseUrl: string): string | null => {
  try {
    return new URL(baseUrl).origin;
  } catch {
    return null;
  }
};

const getRequestPath = (req: IncomingMessage): string => {
  const request = req as IncomingMessage & {
    originalUrl?: string;
    url?: string;
  };
  return request.originalUrl ?? request.url ?? '/';
};

const formatJwtHeaderValue = (token: string, headerName: string): string =>
  headerName.toLowerCase() === 'authorization' ? `Bearer ${token}` : token;

const rewriteOriginHeaders = (
  proxyReq: {
    getHeader(name: string): string | string[] | number | undefined;
    setHeader(name: string, value: string): void;
  },
  targetUrl: string,
  baseUrl: string,
): void => {
  const targetOrigin = resolveTargetOrigin(baseUrl);
  if (!targetOrigin) return;

  if (proxyReq.getHeader('origin')) {
    proxyReq.setHeader('origin', targetOrigin);
  }
  if (proxyReq.getHeader('referer')) {
    proxyReq.setHeader('referer', targetUrl);
  }
};

const parseCookies = (cookieHeader?: string): Record<string, string> => {
  if (!cookieHeader) return {};

  return cookieHeader
    .split(';')
    .reduce<Record<string, string>>((acc, cookiePart) => {
      const [rawName, ...rest] = cookiePart.split('=');
      if (!rawName || rest.length === 0) return acc;
      const name = rawName.trim();
      if (!name) return acc;
      const value = rest.join('=');
      try {
        acc[name] = decodeURIComponent(value);
      } catch {
        // Keep parsing other cookies when one value is malformed.
        acc[name] = value;
      }
      return acc;
    }, {});
};

export const authorizeSession = async (
  req: IncomingMessage,
  config: SessionConfig,
): Promise<SessionUser | null> => {
  currentUsers.delete(req);
  if (!req.headers.cookie || !config.authApiUrl || pendingChecks >= 32)
    return null;
  pendingChecks++;
  try {
    const response = await fetch(config.authApiUrl, {
      headers: { Cookie: req.headers.cookie },
      signal: AbortSignal.timeout(5000),
      redirect: 'error',
    });
    if (
      !response.ok ||
      Number(response.headers.get('content-length') ?? 0) > 16384
    )
      return null;
    const data = await response.json();
    const user = data?.user;
    if (
      data?.success !== true ||
      user?.status !== 'approved' ||
      typeof user.id !== 'string' ||
      typeof user.email !== 'string' ||
      !(
        user.isAdmin === true ||
        (Array.isArray(user.roles) && user.roles.includes('practitioner'))
      )
    )
      return null;
    const sessionUser = {
      userId: user.id,
      email: user.email,
      name: user.name,
      role: user.isAdmin ? 'admin' : 'viewer',
    };
    currentUsers.set(req, sessionUser);
    return sessionUser;
  } catch {
    return null;
  } finally {
    pendingChecks--;
  }
};

const toGrafanaRole = (role?: string): string | undefined => {
  if (!role) return undefined;
  switch (role.toLowerCase()) {
    case 'admin':
      return 'Admin';
    case 'editor':
      return 'Editor';
    case 'grafanaadmin':
      return 'GrafanaAdmin';
    case 'viewer':
    case 'user':
    case 'practitioner':
    case 'researcher':
      return 'Viewer';
    default:
      return undefined;
  }
};

const buildJwtPayload = (
  config: JwtProxyConfig,
  sessionUser: SessionUser,
): jwt.JwtPayload => {
  const nowSeconds = Math.floor(Date.now() / 1000);
  const skewSeconds = config.grafanaJwtIatSkewSeconds || 0;
  const subject = sessionUser.email || sessionUser.userId;
  if (!subject) {
    throw new Error('No Grafana JWT subject available from session');
  }
  const roleFromSession = toGrafanaRole(sessionUser.role);
  const payload: jwt.JwtPayload = {
    sub: subject,
    iat: nowSeconds - skewSeconds,
    staff_id: sessionUser.userId,
  };
  if (sessionUser.email) {
    payload.email = sessionUser.email;
  }
  if (sessionUser.name) {
    payload.name = sessionUser.name;
  }
  if (roleFromSession) {
    payload.role = roleFromSession;
  }
  return payload;
};

const signJwt = (config: JwtProxyConfig, sessionUser: SessionUser): string => {
  const payload = buildJwtPayload(config, sessionUser);
  return jwt.sign(payload, config.grafanaJwtPrivateKey, {
    algorithm: 'RS256',
    issuer: config.grafanaJwtIssuer,
    audience: config.grafanaJwtAudience,
    expiresIn: config.grafanaJwtTtlSeconds,
  });
};

export const createJwtProxy = (config: JwtProxyConfig): RequestHandler => {
  return createProxyMiddleware({
    target: config.grafanaBaseUrl,
    changeOrigin: true,
    ws: false, // Upgrades are authorized explicitly by the server.
    secure: !config.grafanaTlsSkipVerify,
    pathRewrite: (path) => buildProxyPath(path, config),
    on: {
      proxyReq: (proxyReq, req) => {
        const sessionUser = currentUsers.get(req);
        if (!sessionUser) {
          throw new Error('Missing or invalid session cookie');
        }
        const token = signJwt(config, sessionUser);
        const jwtHeaderValue = formatJwtHeaderValue(
          token,
          config.grafanaJwtHeader,
        );
        proxyReq.removeHeader('authorization');
        proxyReq.removeHeader('cookie');
        proxyReq.removeHeader('x-grafana-user');
        proxyReq.setHeader(config.grafanaJwtHeader, jwtHeaderValue);
        if (config.grafanaJwtHeader.toLowerCase() !== 'authorization') {
          proxyReq.setHeader('authorization', `Bearer ${token}`);
        }
        if (config.grafanaOrgId) {
          proxyReq.setHeader('X-Grafana-Org-Id', config.grafanaOrgId);
        }
        const targetPath =
          (proxyReq as { path?: string }).path ??
          buildProxyPath(getRequestPath(req), config);
        const targetUrl = resolveTargetUrl(targetPath, config.grafanaBaseUrl);
        rewriteOriginHeaders(proxyReq, targetUrl, config.grafanaBaseUrl);
        const headers = sanitizeHeaders(
          proxyReq.getHeaders() as Record<string, HeaderValue>,
          [config.grafanaJwtHeader, 'x-grafana-org-id'],
        );
        const bodyBytes = proxyReq.getHeader('content-length');
        const bodyInfo = bodyBytes ? ` bodyBytes=${bodyBytes}` : '';
        const buffered = bufferedBodies.get(req);
        if (buffered) {
          bufferedBodies.delete(req);
          proxyReq.setHeader('content-length', String(buffered.byteLength));
          proxyReq.write(buffered);
          proxyReq.end();
        }
        // eslint-disable-next-line no-console
      },
      proxyReqWs: (proxyReq, req) => {
        const sessionUser = currentUsers.get(req);
        if (!sessionUser) {
          throw new Error('Missing or invalid session cookie');
        }
        const token = signJwt(config, sessionUser);
        const jwtHeaderValue = formatJwtHeaderValue(
          token,
          config.grafanaJwtHeader,
        );
        proxyReq.removeHeader('authorization');
        proxyReq.removeHeader('cookie');
        proxyReq.removeHeader('x-grafana-user');
        proxyReq.setHeader(config.grafanaJwtHeader, jwtHeaderValue);
        if (config.grafanaJwtHeader.toLowerCase() !== 'authorization') {
          proxyReq.setHeader('authorization', `Bearer ${token}`);
        }
        if (config.grafanaOrgId) {
          proxyReq.setHeader('X-Grafana-Org-Id', config.grafanaOrgId);
        }
        const targetPath =
          (proxyReq as { path?: string }).path ??
          buildProxyPath(getRequestPath(req), config);
        const targetUrl = resolveTargetUrl(targetPath, config.grafanaBaseUrl);
        rewriteOriginHeaders(proxyReq, targetUrl, config.grafanaBaseUrl);
        const headers = sanitizeHeaders(
          proxyReq.getHeaders() as Record<string, HeaderValue>,
          [config.grafanaJwtHeader, 'x-grafana-org-id'],
        );
        // eslint-disable-next-line no-console
      },
      proxyRes: (proxyRes, req) => {
        stripHeader(
          proxyRes.headers as Record<string, string | string[] | undefined>,
          'x-frame-options',
        );
        removeFrameAncestors(
          proxyRes.headers as Record<string, string | string[] | undefined>,
        );
        const targetPath = buildProxyPath(getRequestPath(req), config);
        const targetUrl = resolveTargetUrl(targetPath, config.grafanaBaseUrl);
        const headers = sanitizeHeaders(
          proxyRes.headers as Record<string, HeaderValue>,
          ['set-cookie'],
        );
        // eslint-disable-next-line no-console
      },
    },
  });
};
