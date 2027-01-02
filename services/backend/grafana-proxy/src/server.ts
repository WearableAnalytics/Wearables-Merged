import express from 'express';
import jwt from 'jsonwebtoken';
import { Socket } from 'node:net';
import { createJwtProxy, authorizeSession } from './jwtProxy.js';
import { config } from './config.js';

const app = express();
const port = config.port;
const DEFAULT_FROM = 'now-24h';
const DEFAULT_TO = 'now';
const MAX_DEVICE_ID_LENGTH = 1024;
/** Below the proxy prefix. The ClickHouse Grafana serves itself under this path (server.subPath in its chart). */
const TELEMETRY_PATH = '/telemetry';

/**
 * One Grafana behind the proxy. The requests a dashboard makes after loading (queries, scripts, WebSocket) do not
 * name the dashboard, so each Grafana has its own path.
 */
type Grafana = {
  mountPath: string;
  dashboardIds: Set<string>;
  /** only for administrators, and not about a patient */
  adminDashboardIds: Set<string>;
  embedParams: Record<string, string>;
  proxy: ReturnType<typeof createJwtProxy>;
};
/** The most specific path first. */
const grafanas: Grafana[] = [];

const toDashboardIds = (ids: string[]): Set<string> =>
  new Set(ids.filter((id) => /^[A-Za-z0-9_-]+$/.test(id)));

/** Whether a path names one of these dashboards, as /d/<id>, /api/dashboards/uid/<id> or in another way. */
const names = (path: string, ids: Set<string>): boolean =>
  path.split('/').some((part) => {
    try {
      return ids.has(decodeURIComponent(part));
    } catch {
      return true;
    }
  });

const toPath = (prefix: string, suffix: string): string =>
  `${prefix}${suffix}` || '/';
const acceptsHtml = (value: string | string[] | undefined): boolean => {
  if (typeof value === 'string') return value.includes('text/html');
  if (Array.isArray(value))
    return value.some((part) => part.includes('text/html'));
  return false;
};

const queryValue = (value: unknown): string | null => {
  if (typeof value === 'string') {
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : null;
  }
  if (Array.isArray(value) && typeof value[0] === 'string') {
    const trimmed = value[0].trim();
    return trimmed.length > 0 ? trimmed : null;
  }
  return null;
};

const toGrafanaDashboardIdValue = (value: unknown): string | null => {
  const candidate = queryValue(value);
  if (!candidate) return null;
  return /^[A-Za-z0-9_-]+$/.test(candidate) ? candidate : null;
};

const toGrafanaThemeValue = (value: unknown): 'light' | 'dark' => {
  const candidate = queryValue(value)?.toLowerCase();
  return candidate === 'dark' ? 'dark' : 'light';
};

const toGrafanaTimeValue = (value: unknown, defaultValue: string): string => {
  const candidate = queryValue(value);
  if (!candidate) return defaultValue;

  if (/^\d{10,13}$/.test(candidate)) {
    return candidate;
  }
  if (/^now(?:[-+]\d+[smhdwMy])?$/.test(candidate)) {
    return candidate;
  }

  const parsed = Date.parse(candidate);
  if (!Number.isNaN(parsed)) {
    return String(parsed);
  }

  return defaultValue;
};

type CaseTokenPayload = {
  caseId: string;
  patientId: string;
  type: 'case-verification';
};

const normalizeOpaqueDeviceId = (value: string): string | null => {
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (trimmed.length > MAX_DEVICE_ID_LENGTH) return null;
  if (/\s/.test(trimmed)) return null;
  return trimmed;
};

const resolveDeviceId = (rawDeviceId: string): string | null => {
  try {
    const decoded = jwt.verify(rawDeviceId, config.appJwtSecret, {
      algorithms: ['HS256'],
      issuer: config.appJwtIssuer,
    }) as unknown as CaseTokenPayload;

    if (decoded.type !== 'case-verification') {
      return null;
    }

    const resolved = decoded.patientId?.trim();
    if (!resolved) {
      return null;
    }

    return resolved;
  } catch {
    // Fallback for deployments where case/device identifiers are opaque strings.
  }

  const opaqueDeviceId = normalizeOpaqueDeviceId(rawDeviceId);
  if (!opaqueDeviceId) return null;

  return opaqueDeviceId;
};

app.get('/health', (_req, res) => {
  res.json({ status: 'ok' });
});

if (
  config.grafanaBaseUrl &&
  config.grafanaJwtPrivateKey &&
  config.appJwtSecret
) {
  const mountPath = config.proxyPrefix || '/grafana-proxy';
  const embedPath = toPath(mountPath, '/embed');
  if (config.grafanaTelemetryBaseUrl) {
    const telemetryPath = `${mountPath}${TELEMETRY_PATH}`;
    grafanas.push({
      mountPath: telemetryPath,
      dashboardIds: toDashboardIds(config.grafanaTelemetryDashboardIds),
      adminDashboardIds: toDashboardIds(config.grafanaAdminDashboardIds),
      embedParams: {},
      proxy: createJwtProxy({
        ...config,
        proxyPrefix: telemetryPath,
        grafanaBaseUrl: config.grafanaTelemetryBaseUrl,
        grafanaPathPrefix: telemetryPath,
      }),
    });
  }
  grafanas.push({
    mountPath,
    dashboardIds: toDashboardIds(config.grafanaAllowedDashboardIds),
    adminDashboardIds: new Set(),
    embedParams: { 'var-DS_INFLUXDB': config.grafanaDashboardDatasource },
    proxy: createJwtProxy(config),
  });

  app.get(embedPath, async (req, res) => {
    const sessionUser = await authorizeSession(req, config);
    if (!sessionUser) {
      res.status(401).json({ error: 'Missing or invalid session' });
      return;
    }

    const theme = toGrafanaThemeValue(req.query.theme);
    // The only interval on offer, so that nobody can make Grafana query every second.
    const refresh: Record<string, string> = req.query.refresh === '30s' ? { refresh: '30s' } : {};
    const kiosk = {
      '_dash.hideTimePicker': 'true',
      '_dash.hideVariables': 'true',
      '_dash.hideLinks': 'true',
    };
    const dashboardId = toGrafanaDashboardIdValue(req.query.dashboardUid);
    const redirect = (grafana: Grafana, id: string, params: Record<string, string>) => {
      const path = toPath(grafana.mountPath, `/d/${encodeURIComponent(id)}/${encodeURIComponent(id)}`);
      res.setHeader('Cache-Control', 'no-store');
      // Full kiosk mode is enforced by presence of the `kiosk` flag.
      res.redirect(302, `${path}?${new URLSearchParams({ orgId: config.grafanaOrgId || '1', ...params, ...refresh, ...kiosk })}&kiosk`);
    };

    const adminGrafana = grafanas.find((candidate) => dashboardId && candidate.adminDashboardIds.has(dashboardId));
    if (adminGrafana && dashboardId) {
      if (sessionUser.role !== 'admin') {
        res.status(403).json({ error: 'Only for administrators' });
        return;
      }
      redirect(adminGrafana, dashboardId, {
        from: toGrafanaTimeValue(req.query.from, DEFAULT_FROM),
        to: toGrafanaTimeValue(req.query.to, DEFAULT_TO),
        theme,
        timezone: 'browser',
      });
      return;
    }

    const rawDeviceId = queryValue(req.query.deviceId);
    if (!rawDeviceId) {
      res
        .status(400)
        .json({ error: 'Missing required query parameter: deviceId' });
      return;
    }
    if (!config.grafanaDashboardDatasource || grafanas.every((grafana) => grafana.dashboardIds.size === 0)) {
      res.status(500).json({
        error:
          'Proxy is missing GRAFANA_ALLOWED_DASHBOARD_IDS and/or GRAFANA_DASHBOARD_DATASOURCE configuration',
      });
      return;
    }

    const resolvedDeviceId = resolveDeviceId(rawDeviceId);
    if (!resolvedDeviceId) {
      res
        .status(400)
        .json({
          error: 'deviceId must be a non-empty identifier without whitespace',
        });
      return;
    }

    let from = toGrafanaTimeValue(req.query.from, DEFAULT_FROM);
    const to = toGrafanaTimeValue(req.query.to, DEFAULT_TO);
    if (!dashboardId) {
      res
        .status(400)
        .json({ error: 'Missing required query parameter: dashboardUid' });
      return;
    }
    const grafana = grafanas.find((candidate) => candidate.dashboardIds.has(dashboardId));
    if (!grafana) {
      res.status(400).json({
        error:
          'Unsupported dashboardUid. Configure GRAFANA_ALLOWED_DASHBOARD_IDS to allow this dashboard.',
      });
      return;
    }
    if (/^\d+$/.test(from) && /^\d+$/.test(to) && Number(from) >= Number(to)) {
      from = DEFAULT_FROM;
    }

    redirect(grafana, dashboardId, {
      from,
      to,
      theme,
      timezone: 'browser',
      ...grafana.embedParams,
      'var-deviceId': resolvedDeviceId,
    });
  });

  app.use(mountPath, async (req, res, next) => {
    const sessionUser = await authorizeSession(req, config);
    if (!sessionUser) {
      res.status(401).json({ error: 'Missing or invalid session' });
      return;
    }
    res.locals.isAdmin = sessionUser.role === 'admin';
    next();
  });
  for (const { mountPath: grafanaPath, dashboardIds, adminDashboardIds, proxy } of grafanas) {
    app.use(grafanaPath, (req, res, next) => {
      if (!res.locals.isAdmin && names(req.path, adminDashboardIds)) {
        res.status(403).send('Forbidden');
        return;
      }
      const isDashboard = [...dashboardIds, ...adminDashboardIds].some((dashboardId) => {
        const dashboardPath = `/d/${encodeURIComponent(dashboardId)}`;
        return (
          req.path === dashboardPath || req.path.startsWith(`${dashboardPath}/`)
        );
      });
      if (!acceptsHtml(req.headers.accept) || isDashboard) {
        next();
        return;
      }

      // Block Grafana app-shell navigation to home/dashboards/explore/etc.
      res.status(403).send('Forbidden');
    });
    app.use(grafanaPath, proxy);
  }
} else {
  // eslint-disable-next-line no-console
  console.warn(
    'Missing GRAFANA_BASE_URL, GRAFANA_JWT_PRIVATE_KEY, and/or APP_JWT_SECRET; proxy is not mounted.',
  );
}

const server = app.listen(
  port,
  config.listenHost,
  () => {
    // eslint-disable-next-line no-console
    console.log(`Grafana proxy listening on http://${config.listenHost}:${port}`);
  },
);

server.on('upgrade', async (req, socket, head) => {
  if (!(socket instanceof Socket)) {
    socket.destroy();
    return;
  }
  const grafana = grafanas.find(({ mountPath }) =>
    req.url?.startsWith(`${mountPath}/`),
  );
  if (
    !grafana ||
    !(await authorizeSession(req, config))
  ) {
    socket.destroy();
    return;
  }
  const timer = setInterval(async () => {
    if (!(await authorizeSession(req, config))) socket.destroy();
  }, 5000);
  timer.unref();
  socket.once('close', () => clearInterval(timer));
  socket.once('error', () => clearInterval(timer));
  try {
    grafana.proxy.upgrade?.(req, socket, head);
  } catch {
    socket.destroy();
  }
});
