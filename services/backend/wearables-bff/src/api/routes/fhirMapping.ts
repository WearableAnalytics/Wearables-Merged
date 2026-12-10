import express from 'express';
import type { Request, Response } from 'express';
import config from '../../config.js';
import { logger } from '../../logger.js';
import { auth } from '../../middleware.js';

const router = express.Router();

const MAPPER_TIMEOUT_MS = 5000;

async function fetchMapperJson(path: string, init?: RequestInit): Promise<unknown> {
  if (!config.mapperAdminUrl) {
    throw new Error('MAPPER_ADMIN_URL is not configured');
  }
  const base = config.mapperAdminUrl.replace(/\/+$/, '');
  const response = await fetch(`${base}${path}`, {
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
  try {
    const [mapping, stats] = await Promise.all([
      fetchMapperJson('/internal/mapping'),
      fetchMapperJson('/internal/stats'),
    ]);
    return res.json({
      online: true,
      mapping,
      stats,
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

router.post('/admin/fhir-mapping/dry-run', auth.adminOnly, async (req: Request, res: Response) => {
  if (!config.mapperAdminUrl) {
    return res.status(503).json({
      message: 'MAPPER_ADMIN_URL is not configured on wearables-bff.',
      code: 'MAPPER_UNAVAILABLE',
    });
  }
  const payload = typeof req.body?.payload === 'string'
    ? req.body.payload
    : JSON.stringify(req.body ?? {});
  try {
    const result = await fetchMapperJson('/internal/dry-run', {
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

export default router;
