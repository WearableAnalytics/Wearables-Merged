import express from 'express';
import type { NextFunction, Request, Response } from 'express';
import { Readable } from 'stream';
import { pipeline } from 'node:stream/promises';
import type { ReadableStream as WebReadableStream } from 'stream/web';
import config from '../../config.js';
import { logger } from '../../logger.js';
import {
  canAccessPatient,
  getUserPatientAccess,
  handleAccessControlError,
  sendPatientAccessDenied,
} from '../../services/accessControl.js';
import { sendControlError } from '../../clients/controlApi.js';
import { getUserFromRequest } from '../../middleware.js';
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
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const METADATA_ALLOWLIST_PATHS = new Set([
  '/docs',
  '/redoc',
  '/openapi.json',
  '/v1/measurements/types',
  '/health',
  '/ready',
]);

const normalizePath = (value: string): string =>
  value.length > 1 ? value.replace(/\/+$/, '') : value;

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
      req.user = {
        userId: check.owner.id,
        email: check.owner.email,
        name: check.owner.name,
        isAdmin: check.owner.isAdmin,
        roles: check.owner.roles,
        status: check.owner.status,
        sessionVersion: check.owner.authVersion,
        adminRequestStatus: check.owner.adminRequestStatus,
        roleRequestStatuses: check.owner.roleRequestStatuses,
      };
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
  async (req: Request, res: Response) => {
    if (!config.extractionApiUrl) {
      res.status(503).json({ error: 'Extraction API is not configured' });
      return;
    }

    let upstreamUrl = `${config.extractionApiUrl}${req.url}`;

    try {
      const access = await getUserPatientAccess(req.user);
      const normalizedPath = normalizePath(req.path);
      if (!access.unrestricted && !METADATA_ALLOWLIST_PATHS.has(normalizedPath)) {
        const parsedUrl = new URL(req.url, 'http://extraction.local');
        const patientIdParams = parsedUrl.searchParams.getAll('patient_id');
        if (patientIdParams.length > 1 || Array.isArray(req.query.patient_id)) {
          res.status(400).json({
            error: 'Multiple patient_id query parameters are not allowed',
            code: 'INVALID_PATIENT_ID',
          });
          return;
        }

        // Only accept snake_case patient_id -> extraction-service ignores camelCase patientId
        const queryPatient = patientIdParams.length === 1 ? patientIdParams[0].trim() : '';
        const pathMatch = normalizedPath.match(/\/patients\/([0-9a-f-]{36})(?:\/|$)/i);
        const pathPatient = pathMatch?.[1]?.trim() ?? '';

        if (queryPatient && pathPatient && queryPatient.toLowerCase() !== pathPatient.toLowerCase()) {
          res.status(400).json({
            error: 'Conflicting patient_id values in path and query',
            code: 'INVALID_PATIENT_ID',
          });
          return;
        }

        const requestedPatient = queryPatient || pathPatient;
        if (!requestedPatient) {
          res.status(403).json({
            error: 'Bulk exports require unrestricted access or a permitted patient_id',
            code: 'PATIENT_ACCESS_RESTRICTED',
          });
          return;
        }

        const normalizedPatient = requestedPatient.toLowerCase();
        if (!canAccessPatient(access, normalizedPatient)) {
          sendPatientAccessDenied(res);
          return;
        }

        if (queryPatient) {
          parsedUrl.searchParams.delete('patientId');
          parsedUrl.searchParams.set(
            'patient_id',
            UUID_RE.test(queryPatient) ? normalizedPatient : queryPatient,
          );
          upstreamUrl = `${config.extractionApiUrl}${parsedUrl.pathname}${parsedUrl.search}`;
        }
      }
    } catch (error) {
      if (handleAccessControlError(res, error)) return;
      res.status(503).json({ error: 'Current policy is unavailable', code: 'POLICY_UNAVAILABLE' });
      return;
    }

    // req.url is relative to the mount point, e.g. /v1/measurements?patient_id=...
    const abort = new AbortController();
    res.on('close', () => abort.abort());

    try {
      const upstream = await fetch(upstreamUrl, {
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
