import crypto from 'node:crypto';
import dns from 'node:dns/promises';
import express from 'express';
import type { Request, Response } from 'express';
import { databaseApiClient } from '../../clients/databaseApi.js';
import config from '../../config.js';
import { logger } from '../../logger.js';
import { auth } from '../../middleware.js';

const router = express.Router();

const MAPPER_TIMEOUT_MS = 5000;
const MAX_COLLECTED_DIAGNOSTICS = 200;

type RawDlqError = {
  timestamp: string;
  stage: string;
  error: string;
  preview: string;
};

type RawWarning = {
  timestamp: string;
  logger: string;
  message: string;
};

type MapperStatsPayload = {
  mappedCount?: number;
  dlqCount?: number;
  validationFailedCount?: number;
  warningCount?: number;
  recentErrors?: RawDlqError[];
  recentWarnings?: RawWarning[];
};

type StoredDlqError = RawDlqError & { id: string };
type StoredWarning = RawWarning & { id: string };

const collectedErrors = new Map<string, StoredDlqError>();
const collectedWarnings = new Map<string, StoredWarning>();
const dismissedErrorIds = new Set<string>();
const dismissedWarningIds = new Set<string>();
const syncedMappingVersions = new Set<string>();

type MapperSummaryPayload = {
  mappingPath?: string;
  artifactVersion?: string;
  imageVersion?: string;
  mappingContentHash?: string;
  numericContract?: string;
  validationFrequency?: number;
  rawYaml?: string;
  categories?: Array<{ category?: string; path?: string; metrics?: unknown[] }>;
};

function resolveMappingContentHash(mapping: MapperSummaryPayload): string {
  if (typeof mapping.mappingContentHash === 'string' && mapping.mappingContentHash.trim()) {
    return mapping.mappingContentHash.trim();
  }
  const raw = typeof mapping.rawYaml === 'string' ? mapping.rawYaml : '';
  return `sha256:${crypto.createHash('sha256').update(raw, 'utf8').digest('hex')}`;
}

function countMetricsInMapping(mapping: MapperSummaryPayload): number {
  if (!Array.isArray(mapping.categories)) return 0;
  return mapping.categories.reduce(
    (sum, cat) => sum + (Array.isArray(cat.metrics) ? cat.metrics.length : 0),
    0,
  );
}

async function ensureActiveMappingSyncedToDb(mapping: MapperSummaryPayload): Promise<string> {
  const version = resolveMappingContentHash(mapping);
  if (syncedMappingVersions.has(version)) {
    return version;
  }
  try {
    const result = await databaseApiClient.registerFhirMappingVersion(version, {
      ...mapping,
      mappingContentHash: version,
      metricCount: countMetricsInMapping(mapping),
      sourceOfTruth: 'git',
      syncedAt: new Date().toISOString(),
    });
    syncedMappingVersions.add(version);
    logger.info('fhir_mapping.version_synced', { version, status: result.status });
  } catch (error) {
    logger.warn('fhir_mapping.version_sync_failed', {
      version,
      message: error instanceof Error ? error.message : String(error),
    });
  }
  return version;
}

function trimCollected<T extends { timestamp: string }>(store: Map<string, T>) {
  if (store.size <= MAX_COLLECTED_DIAGNOSTICS) {
    return;
  }
  const sorted = Array.from(store.entries()).sort((a, b) =>
    b[1].timestamp.localeCompare(a[1].timestamp),
  );
  store.clear();
  for (const [k, v] of sorted.slice(0, MAX_COLLECTED_DIAGNOSTICS)) {
    store.set(k, v);
  }
}

async function resolveMapperBaseUrls(): Promise<string[]> {
  if (!config.mapperAdminUrl) {
    throw new Error('MAPPER_ADMIN_URL is not configured');
  }
  const base = config.mapperAdminUrl.replace(/\/+$/, '');
  try {
    const parsed = new URL(base);
    const parts = parsed.hostname.split('.');
    if (parts[0] && !parts[0].endsWith('-headless') && !/^\d+\.\d+\.\d+\.\d+$/.test(parsed.hostname) && parsed.hostname !== 'localhost') {
      parts[0] = `${parts[0]}-headless`;
      const headlessHost = parts.join('.');
      const ips = await dns.resolve4(headlessHost);
      if (ips.length > 0) {
        const portPart = parsed.port ? `:${parsed.port}` : '';
        return ips.map((ip) => `${parsed.protocol}//${ip}${portPart}`);
      }
    }
  } catch {
    // Fallback (local dev)
  }
  return [base];
}

async function fetchMapperJson(baseUrl: string, path: string, init?: RequestInit): Promise<unknown> {
  const response = await fetch(`${baseUrl}${path}`, {
    ...init,
    signal: AbortSignal.timeout(MAPPER_TIMEOUT_MS),
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`Mapper admin API returned HTTP ${response.status}: ${text.slice(0, 200)}`);
  }
  return text ? JSON.parse(text) : {};
}

router.get('/admin/fhir-mapping', auth.adminOnly, async (_req: Request, res: Response) => {
  if (!config.mapperAdminUrl) {
    return res.json({
      online: false,
      error: 'MAPPER_ADMIN_URL is not configured on wearables-bff.',
      mapping: null,
      stats: null,
    });
  }
  const base = config.mapperAdminUrl.replace(/\/+$/, '');
  try {
    const [mapping, podUrls] = await Promise.all([
      fetchMapperJson(base, '/internal/mapping'),
      resolveMapperBaseUrls(),
    ]);

    const statsResults = await Promise.allSettled(
      podUrls.map((url) => fetchMapperJson(url, '/internal/stats') as Promise<MapperStatsPayload>),
    );

    let mappedCount = 0;
    let dlqCount = 0;
    let validationFailedCount = 0;
    let warningCount = 0;
    let anyStatsOk = false;

    for (const result of statsResults) {
      if (result.status !== 'fulfilled') {
        continue;
      }
      anyStatsOk = true;
      const pod = result.value;
      mappedCount += Number(pod.mappedCount ?? 0);
      dlqCount += Number(pod.dlqCount ?? 0);
      validationFailedCount += Number(pod.validationFailedCount ?? 0);
      warningCount += Number(pod.warningCount ?? 0);

      for (const rec of pod.recentErrors ?? []) {
        const id = `${rec.timestamp}|${rec.stage}|${rec.error}`;
        if (!dismissedErrorIds.has(id)) {
          collectedErrors.set(id, { ...rec, id });
        }
      }
      for (const rec of pod.recentWarnings ?? []) {
        const id = `${rec.timestamp}|${rec.logger}|${rec.message}`;
        if (!dismissedWarningIds.has(id)) {
          collectedWarnings.set(id, { ...rec, id });
        }
      }
    }

    if (!anyStatsOk) {
      throw new Error('Unable to reach any mapper pod stats endpoint');
    }

    trimCollected(collectedErrors);
    trimCollected(collectedWarnings);

    const recentErrors = Array.from(collectedErrors.values()).sort((a, b) =>
      b.timestamp.localeCompare(a.timestamp),
    );
    const recentWarnings = Array.from(collectedWarnings.values()).sort((a, b) =>
      b.timestamp.localeCompare(a.timestamp),
    );

    const mappingObj = (mapping ?? {}) as MapperSummaryPayload;
    const mappingContentHash = await ensureActiveMappingSyncedToDb(mappingObj);

    return res.json({
      online: true,
      mapping: {
        ...mappingObj,
        mappingContentHash,
      },
      stats: {
        mappedCount,
        dlqCount,
        validationFailedCount,
        warningCount,
        recentErrors,
        recentWarnings,
      },
    });
  } catch (error) {
    logger.warn('fhir_mapping.fetch_failed', {
      message: error instanceof Error ? error.message : String(error),
    });
    return res.json({
      online: false,
      error: error instanceof Error ? error.message : 'Unable to reach FHIR mapper service.',
      mapping: null,
      stats: null,
    });
  }
});

router.post('/admin/fhir-mapping/dismiss', auth.adminOnly, (req: Request, res: Response) => {
  const kind = req.body?.kind;
  const singleId = typeof req.body?.id === 'string' && req.body.id ? [req.body.id] : [];
  const multiIds = Array.isArray(req.body?.ids)
    ? req.body.ids.filter((x: unknown): x is string => typeof x === 'string' && x.length > 0)
    : [];
  const ids = [...new Set([...singleId, ...multiIds])];
  if (ids.length === 0 || (kind !== 'error' && kind !== 'warning')) {
    return res.status(400).json({ message: 'Valid kind ("error" | "warning") and id/ids are required.' });
  }
  for (const id of ids) {
    if (kind === 'error') {
      dismissedErrorIds.add(id);
      collectedErrors.delete(id);
    } else {
      dismissedWarningIds.add(id);
      collectedWarnings.delete(id);
    }
  }
  return res.json({ ok: true });
});

router.post('/admin/fhir-mapping/clear', auth.adminOnly, async (req: Request, res: Response) => {
  const rawKind = req.body?.kind;
  const kind = rawKind === 'error' || rawKind === 'warning' ? rawKind : 'all';

  if (kind === 'all' || kind === 'error') {
    for (const id of collectedErrors.keys()) {
      dismissedErrorIds.add(id);
    }
    collectedErrors.clear();
  }
  if (kind === 'all' || kind === 'warning') {
    for (const id of collectedWarnings.keys()) {
      dismissedWarningIds.add(id);
    }
    collectedWarnings.clear();
  }

  if (config.mapperAdminUrl) {
    try {
      const podUrls = await resolveMapperBaseUrls();
      await Promise.allSettled(
        podUrls.map((url) =>
          fetchMapperJson(url, '/internal/stats/clear', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ kind }),
          }),
        ),
      );
    } catch {
      // Clear
    }
  }

  return res.json({ ok: true });
});

router.get('/admin/fhir-mapping/loinc-search', auth.adminOnly, async (req: Request, res: Response) => {
  const q = typeof req.query.q === 'string' ? req.query.q.trim() : '';
  if (q.length < 2) {
    return res.json({ results: [] });
  }
  try {
    const url = new URL('https://clinicaltables.nlm.nih.gov/api/loinc_items/v3/search');
    url.searchParams.set('terms', q);
    url.searchParams.set('maxList', '8');
    url.searchParams.set('df', 'LOINC_NUM,LONG_COMMON_NAME,COMPONENT');

    const response = await fetch(url, {
      signal: AbortSignal.timeout(MAPPER_TIMEOUT_MS),
    });
    if (!response.ok) {
      throw new Error(`LOINC API returned HTTP ${response.status}`);
    }
    const payload = (await response.json()) as [
      number?,
      string[]?,
      Record<string, unknown>?,
      Array<[string?, string?, string?]>?,
    ];
    const rows = Array.isArray(payload?.[3]) ? payload[3] : [];
    const results = rows
      .filter((row) => Array.isArray(row) && row[0])
      .map((row) => ({
        code: String(row[0] ?? '').trim(),
        display: String(row[1] ?? row[2] ?? '').trim(),
        component: String(row[2] ?? '').trim(),
      }));
    return res.json({ results });
  } catch (error) {
    logger.warn('fhir_mapping.loinc_search_failed', {
      message: error instanceof Error ? error.message : String(error),
    });
    return res.status(502).json({
      message: error instanceof Error ? error.message : 'LOINC lookup failed.',
      results: [],
    });
  }
});

router.post('/admin/fhir-mapping/dry-run', auth.adminOnly, async (req: Request, res: Response) => {
  if (!config.mapperAdminUrl) {
    return res.status(503).json({
      message: 'MAPPER_ADMIN_URL is not configured on wearables-bff.',
      code: 'MAPPER_UNAVAILABLE',
    });
  }
  const base = config.mapperAdminUrl.replace(/\/+$/, '');
  const payload = typeof req.body?.payload === 'string'
    ? req.body.payload
    : JSON.stringify(req.body ?? {});
  try {
    const result = await fetchMapperJson(base, '/internal/dry-run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: payload,
    });
    return res.json(result);
  } catch (error) {
    logger.warn('fhir_mapping.dry_run_failed', {
      message: error instanceof Error ? error.message : String(error),
    });
    return res.status(502).json({
      message: error instanceof Error ? error.message : 'Dry-run request failed.',
      code: 'MAPPER_DRY_RUN_FAILED',
    });
  }
});

router.get('/admin/fhir-mapping/versions', auth.adminOnly, async (_req: Request, res: Response) => {
  let activeVersion: string | null = null;
  if (config.mapperAdminUrl) {
    try {
      const base = config.mapperAdminUrl.replace(/\/+$/, '');
      const mapping = (await fetchMapperJson(base, '/internal/mapping')) as MapperSummaryPayload;
      activeVersion = await ensureActiveMappingSyncedToDb(mapping);
    } catch {
      // Non-fatal: still return persisted DB version history even if mapper is temporarily unreachable
    }
  }

  try {
    const rows = await databaseApiClient.listFhirMappings();
    const versions = rows.map((row) => {
      const fm = (row.full_mapping ?? {}) as Record<string, unknown>;
      const cats = Array.isArray(fm.categories)
        ? (fm.categories as Array<{ metrics?: unknown[] }>)
        : [];
      const computedCount = cats.reduce(
        (sum, c) => sum + (Array.isArray(c.metrics) ? c.metrics.length : 0),
        0,
      );
      const metricCount =
        typeof fm.metricCount === 'number' ? fm.metricCount : computedCount;
      return {
        id: row.id,
        version: row.version,
        imageVersion: typeof fm.imageVersion === 'string' ? fm.imageVersion : '',
        artifactVersion: typeof fm.artifactVersion === 'string' ? fm.artifactVersion : '',
        numericContract: typeof fm.numericContract === 'string' ? fm.numericContract : '',
        sourceOfTruth: typeof fm.sourceOfTruth === 'string' ? fm.sourceOfTruth : 'git',
        syncedAt: typeof fm.syncedAt === 'string' ? fm.syncedAt : null,
        metricCount,
        rawYaml: typeof fm.rawYaml === 'string' ? fm.rawYaml : '',
        isActive: activeVersion !== null && row.version === activeVersion,
      };
    });
    return res.json({ activeVersion, versions });
  } catch (error) {
    logger.warn('fhir_mapping.versions_fetch_failed', {
      message: error instanceof Error ? error.message : String(error),
    });
    return res.status(502).json({
      message: error instanceof Error ? error.message : 'Unable to load FHIR mapping versions from database.',
      activeVersion,
      versions: [],
    });
  }
});

export async function syncActiveFhirMappingOnStartup(): Promise<void> {
  if (!config.mapperAdminUrl || config.useMockData) {
    return;
  }
  try {
    const base = config.mapperAdminUrl.replace(/\/+$/, '');
    const mapping = (await fetchMapperJson(base, '/internal/mapping')) as MapperSummaryPayload;
    await ensureActiveMappingSyncedToDb(mapping);
  } catch (error) {
    logger.warn('fhir_mapping.startup_sync_skipped', {
      message: error instanceof Error ? error.message : String(error),
    });
  }
}

export default router;
