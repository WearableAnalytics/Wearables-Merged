import express from 'express';
import type { NextFunction, Request, Response } from 'express';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import type { ReadableStream as WebReadableStream } from 'node:stream/web';
import config from '../../config.js';
import { logger } from '../../logger.js';
import { sendControlError } from '../../clients/controlApi.js';
import { compressHealthData, getUserFromRequest } from '../../middleware.js';
import { checkApiToken } from '../../services/apiTokens.js';

/**
 * Researcher-facing extraction API (services/backend/extraction-service), proxied
 * under `${API_PREFIX}/extraction`. Includes its Swagger UI at `/extraction/docs`.
 *
 * Access: a logged-in, approved researcher or admin (session cookie), or a
 * personal API token from the web app's API Access page as a Bearer token.
 */
const router = express.Router();

const FORWARDED_RESPONSE_HEADERS = ['content-type', 'content-disposition'];

const bearerToken = (req: Request): string | undefined => {
  const header = req.headers.authorization;
  if (!header?.startsWith('Bearer ')) return undefined;
  return header.slice('Bearer '.length).trim() || undefined;
};

export const requireExtractionAccess = async (
  req: Request,
  res: Response,
  next: NextFunction,
): Promise<void> => {
  const token = bearerToken(req);
  if (token !== undefined) {
    try {
      const check = await checkApiToken(token);
      if (!check.ok) {
        res.status(check.status).json({ error: check.error });
        return;
      }
      res.locals.apiTokenOwner = check.record.owner_email;
      next();
    } catch (error) {
      logger.error('API token check failed', error as Error);
      res
        .status(503)
        .json({ error: 'Token check unavailable, try again later' });
    }
    return;
  }

  let user;
  try {
    user = await getUserFromRequest(req);
  } catch (error) {
    if (!sendControlError(res, error))
      res.status(503).json({ error: 'Account authority unavailable' });
    return;
  }
  if (!user) {
    res.status(401).json({ error: 'Authentication required' });
    return;
  }
  if (user.status === 'pending' || user.status === 'denied') {
    res
      .status(403)
      .json({ error: 'Account not approved', code: 'ACCOUNT_NOT_APPROVED' });
    return;
  }
  if (!user.isAdmin && !user.roles?.includes('researcher')) {
    res
      .status(403)
      .json({
        error: 'Researcher access required',
        code: 'RESEARCHER_REQUIRED',
      });
    return;
  }
  req.user = user;
  next();
};

router.get(
  '/*',
  requireExtractionAccess,
  compressHealthData,
  async (req: Request, res: Response) => {
    if (!config.extractionApiUrl) {
      res.status(503).json({ error: 'Extraction API is not configured' });
      return;
    }

    // req.url is relative to the mount point, e.g. /v1/measurements?patient_id=...
    const target = `${config.extractionApiUrl}${req.url}`;
    const abort = new AbortController();
    res.on('close', () => abort.abort());

    try {
      const upstream = await fetch(target, {
        headers: { accept: req.headers.accept ?? '*/*' },
        signal: abort.signal,
      });

      res.status(upstream.status);
      for (const name of FORWARDED_RESPONSE_HEADERS) {
        const value = upstream.headers.get(name);
        if (value) res.setHeader(name, value);
      }
      if (!upstream.body) {
        res.end();
        return;
      }
      // Propagate an incomplete upstream body to the client and handle the stream error here.
      res.flushHeaders();
      await pipeline(Readable.fromWeb(upstream.body as WebReadableStream), res);
    } catch (error) {
      if (abort.signal.aborted || res.destroyed) return;
      logger.error('Extraction API request failed', error as Error);
      if (!res.headersSent) {
        res.status(502).json({ error: 'Extraction API unavailable' });
      } else {
        res.destroy();
      }
    }
  },
);

export default router;
