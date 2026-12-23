import 'dotenv/config';
import { isIP } from 'node:net';
import { readFileSync } from 'fs';

const normalizePrefix = (value: string): string => {
  const trimmed = value.trim();
  if (!trimmed || trimmed === '/') return '';
  const withSlash = trimmed.startsWith('/') ? trimmed : `/${trimmed}`;
  return withSlash.endsWith('/') ? withSlash.slice(0, -1) : withSlash;
};

const parseCsvList = (value: string): string[] =>
  value
    .split(',')
    .map((part) => part.trim())
    .filter((part) => part.length > 0);

const readPrivateKey = (): string | null => {
  if (process.env.GRAFANA_JWT_PRIVATE_KEY) {
    return process.env.GRAFANA_JWT_PRIVATE_KEY.replace(/\\n/g, '\n');
  }
  if (process.env.GRAFANA_JWT_PRIVATE_KEY_PATH) {
    return readFileSync(process.env.GRAFANA_JWT_PRIVATE_KEY_PATH, 'utf8');
  }
  return null;
};

const grafanaPrivateKey = readPrivateKey();

const allowPrivateAuthorityHttp = process.env.ALLOW_PRIVATE_AUTHORITY_HTTP === 'true';
const authApiUrl = process.env.AUTH_API_URL ?? '';
const listenHost = process.env.LISTEN_HOST ?? '0.0.0.0';
if (!isIP(listenHost)) throw new Error('LISTEN_HOST must be an IP address.');
if (authApiUrl) {
  const url = new URL(authApiUrl);
  const isClusterService = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.svc(?:\.cluster\.local)?$/.test(url.hostname);
  if (
    url.username ||
    url.password ||
    (url.protocol !== 'https:' &&
      !(
        url.protocol === 'http:' &&
        (['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) ||
          process.env.NODE_ENV === 'development' || (allowPrivateAuthorityHttp && isClusterService))
      ))
  )
    throw new Error(
      'AUTH_API_URL must use HTTPS, loopback HTTP or explicitly enabled Kubernetes service HTTP.',
    );
}
export const config = {
  listenHost,
  authApiUrl,
  port: Number(process.env.PORT) || 3002,
  proxyPrefix: normalizePrefix(process.env.PROXY_PREFIX ?? '/grafana-proxy'),
  grafanaBaseUrl: process.env.GRAFANA_BASE_URL ?? '',
  grafanaPathPrefix: normalizePrefix(process.env.GRAFANA_PATH_PREFIX ?? ''),
  grafanaAllowedDashboardIds: parseCsvList(
    process.env.GRAFANA_ALLOWED_DASHBOARD_IDS ?? '',
  ),
  // Second Grafana, on ClickHouse, for its own list of dashboards (server.ts).
  grafanaTelemetryBaseUrl: process.env.GRAFANA_TELEMETRY_BASE_URL ?? '',
  grafanaTelemetryDashboardIds: parseCsvList(
    process.env.GRAFANA_TELEMETRY_DASHBOARD_IDS ?? '',
  ),
  // Dashboards of the ClickHouse Grafana about the platform itself: only for administrators, without a patient.
  grafanaAdminDashboardIds: parseCsvList(
    process.env.GRAFANA_ADMIN_DASHBOARD_IDS ?? '',
  ),
  grafanaDashboardDatasource: process.env.GRAFANA_DASHBOARD_DATASOURCE ?? '',
  grafanaTlsSkipVerify: process.env.GRAFANA_TLS_SKIP_VERIFY === 'true',
  grafanaJwtHeader: process.env.GRAFANA_JWT_HEADER ?? 'X-JWT-Assertion',
  grafanaJwtIssuer: process.env.GRAFANA_JWT_ISSUER ?? 'wearables-grafana-proxy',
  grafanaJwtAudience: process.env.GRAFANA_JWT_AUDIENCE ?? 'grafana',
  grafanaJwtTtlSeconds: Number(process.env.GRAFANA_JWT_TTL_SECONDS) || 300,
  grafanaOrgId: process.env.GRAFANA_ORG_ID ?? '',
  grafanaJwtPrivateKey: grafanaPrivateKey ?? '',
  grafanaJwtIatSkewSeconds:
    Number(process.env.GRAFANA_JWT_IAT_SKEW_SECONDS) || 0,
  appJwtSecret: process.env.APP_JWT_SECRET ?? '',
  appJwtIssuer: process.env.APP_JWT_ISSUER ?? 'wearables-bff',
};
