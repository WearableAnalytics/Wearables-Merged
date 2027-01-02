import cors from 'cors';
import express, { Request, Response } from 'express';
import config from './config.js';
import authRouter from './api/routes/auth.js';
import extractionRouter from './api/routes/extraction.js';
import apiTokensRouter from './api/routes/apiTokens.js';
import accessRouter from './api/routes/access.js';
import fhirMappingRouter, { syncActiveFhirMappingOnStartup } from './api/routes/fhirMapping.js';
import { clinicalRouter } from './api/routes/clinical.js';
import hospitalCasesRouter from './api/routes/hospitalCases.js';
import {
  auth,
  getUserFromRequest,
  requestLogger,
  admitHttpRequest,
  requireCommandOrigin,
} from './middleware.js';
import { logger } from './logger.js';
import { initializeUsers } from './services/userStore.js';
import { patientService, caseService } from './services/index.js';
import {
  canAccessPatient,
  getUserPatientAccess,
  handleAccessControlError,
  sendPatientAccessDenied,
} from './services/accessControl.js';
import { databaseApiClient, type TelemetryPoint } from './clients/databaseApi.js';
import { liveTelemetryBus } from './services/liveTelemetryBus.js';
import { tokenService } from './services/tokenService.js';
import type { CasesVerifyTokenPostRequest } from './api/openapi-client/models/index.js';

const app = express();
if (config.trustedProxyCidrs.length)
  app.set('trust proxy', config.trustedProxyCidrs);

app.use(cors({ origin: config.frontendOrigins, credentials: true }));
app.use(admitHttpRequest);
app.use(express.json({ limit: '32kb' }));
app.use(requestLogger);
app.use(config.apiPrefix, (_req, res, next) => {
  res.setHeader('Cache-Control', 'no-store');
  next();
});
app.use(config.apiPrefix, requireCommandOrigin);
app.use(config.apiPrefix, authRouter);

const route = (path: string) => `${config.apiPrefix}${path}`;

function sendError(
  res: Response,
  status: number,
  message: string,
  code?: string,
) {
  return res.status(status).json({ message, code });
}

type CasesVerifyTokenBody = CasesVerifyTokenPostRequest;

app.get(route('/health'), (_req, res) => {
  res.json({ status: 'ok' });
});

// Has its own auth: researcher/admin session or a personal API token.
app.use(route('/extraction'), extractionRouter);

app.use(config.apiPrefix, auth.required);

// Personal export API tokens: researchers manage their own, admins can revoke any.
app.use(config.apiPrefix, apiTokensRouter);
app.use(config.apiPrefix, accessRouter);
app.use(config.apiPrefix, fhirMappingRouter);

app.use(config.apiPrefix, auth.practitionerOrAdmin);

app.use(
  route('/clinical'),
  clinicalRouter({
    chat: config.clinicalChatApiUrl,
    scheduler: config.clinicalSchedulerApiUrl,
  }),
);

app.use(config.apiPrefix, hospitalCasesRouter);

app.get(route('/patients'), async (req, res) => {
  try {
    const [patients, access] = await Promise.all([
      patientService.listPatients(),
      getUserPatientAccess(req.user),
    ]);
    if (access.unrestricted) {
      return res.json(patients);
    }
    return res.json(patients.filter((p) => canAccessPatient(access, p.patientId)));
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error listing patients', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/patients/:patientId'), async (req, res) => {
  try {
    const access = await getUserPatientAccess(req.user);
    if (!canAccessPatient(access, req.params.patientId)) {
      return sendPatientAccessDenied(res);
    }
    const patient = await patientService.getPatient(req.params.patientId);
    if (!patient) {
      return sendError(res, 404, 'Patient not found', 'NOT_FOUND');
    }

    return res.json(patient);
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error fetching patient', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/patients/:patientId/cases'), async (req, res) => {
  try {
    const access = await getUserPatientAccess(req.user);
    if (!canAccessPatient(access, req.params.patientId)) {
      return sendPatientAccessDenied(res);
    }
    const patient = await patientService.getPatient(req.params.patientId);
    if (!patient) {
      return sendError(res, 404, 'Patient not found', 'NOT_FOUND');
    }

    const cases = await patientService.getPatientCases(req.params.patientId);
    return res.json(cases);
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error fetching patient cases', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/cases'), async (req, res) => {
  try {
    const [cases, access] = await Promise.all([
      caseService.listCases(),
      getUserPatientAccess(req.user),
    ]);
    if (access.unrestricted) {
      return res.json(cases);
    }
    return res.json(cases.filter((c) => canAccessPatient(access, c.patientId)));
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error listing cases', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/cases/:caseId'), async (req, res) => {
  try {
    const [caseRecord, access] = await Promise.all([
      caseService.getCase(req.params.caseId),
      getUserPatientAccess(req.user),
    ]);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
    }
    if (!canAccessPatient(access, caseRecord.patientId)) {
      return sendPatientAccessDenied(res);
    }

    return res.json(caseRecord);
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error fetching case', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/cases/:caseId/connections'), async (req, res) => {
  try {
    const [caseRecord, access] = await Promise.all([
      caseService.getCase(req.params.caseId),
      getUserPatientAccess(req.user),
    ]);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
    }
    if (!canAccessPatient(access, caseRecord.patientId)) {
      return sendPatientAccessDenied(res);
    }

    if (!config.cloudConnectorUrl) {
      return res.json({
        caseId: caseRecord.caseId,
        patientId: caseRecord.patientId,
        connections: [],
      });
    }

    const serviceJwt = tokenService.generateShortLivedCaseToken(
      caseRecord.caseId,
      caseRecord.patientId,
      60,
    );
    const response = await fetch(`${config.cloudConnectorUrl}/connections`, {
      method: 'GET',
      headers: {
        Authorization: `Bearer ${serviceJwt}`,
        Accept: 'application/json',
      },
      signal: AbortSignal.timeout(5000),
    });

    if (!response.ok) {
      logger.warn('Failed to fetch cloud connections for case', {
        caseId: caseRecord.caseId,
        status: response.status,
      });
      return res.json({
        caseId: caseRecord.caseId,
        patientId: caseRecord.patientId,
        connections: [],
        unavailable: true,
      });
    }

    const payload = (await response.json()) as {
      connections?: Array<Record<string, unknown>>;
    };
    const rawList = Array.isArray(payload.connections) ? payload.connections : [];
    const connections = rawList
      .filter((c): c is Record<string, unknown> => Boolean(c && typeof c.provider === 'string'))
      .map((c) => ({
        provider: String(c.provider),
        authStatus: c.auth_status === 'reauth_required' ? 'reauth_required' : 'ok',
        authError: typeof c.auth_error === 'string' ? c.auth_error : null,
        authFailedAt: typeof c.auth_failed_at === 'string' ? c.auth_failed_at : null,
        lastSyncedAt: typeof c.last_synced_at === 'string' ? c.last_synced_at : null,
        linkedAt: typeof c.linked_at === 'string' ? c.linked_at : null,
        expiresAt: typeof c.expires_at === 'number' ? c.expires_at : null,
      }));

    return res.json({
      caseId: caseRecord.caseId,
      patientId: caseRecord.patientId,
      connections,
    });
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.warn('Error fetching cloud connections for case', {
      caseId: req.params.caseId,
      error: error instanceof Error ? error.message : String(error),
    });
    return res.json({
      caseId: req.params.caseId,
      connections: [],
      unavailable: true,
    });
  }
});

app.get(route('/cases/:caseId/telemetry/latest'), async (req, res) => {
  try {
    const [caseRecord, access] = await Promise.all([
      caseService.getCase(req.params.caseId),
      getUserPatientAccess(req.user),
    ]);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
    }
    if (!canAccessPatient(access, caseRecord.patientId)) {
      return sendPatientAccessDenied(res);
    }

    const latestTimestamp = await databaseApiClient.getLatestTelemetryTimestamp(
      caseRecord.patientId,
    );

    return res.json({
      caseId: caseRecord.caseId,
      patientId: caseRecord.patientId,
      latestTimestamp,
    });
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error fetching latest case telemetry timestamp', error as Error);
    return sendError(res, 502, 'Unable to load telemetry from db-lord');
  }
});

app.post(route('/internal/telemetry-notify'), (req, res) => {
  const token = req.header('X-Legacy-Operator-Token');
  if (!token || token !== config.databaseOperatorToken) {
    return sendError(res, 401, 'Unauthorized', 'UNAUTHORIZED');
  }
  const body = (req.body ?? {}) as {
    patientId?: string;
    patientIds?: string[];
    latestTimestamp?: string;
  };
  const ids = [
    ...(typeof body.patientId === 'string' ? [body.patientId] : []),
    ...(Array.isArray(body.patientIds)
      ? body.patientIds.filter((id): id is string => typeof id === 'string')
      : []),
  ];
  const ts =
    typeof body.latestTimestamp === 'string' && body.latestTimestamp.trim()
      ? body.latestTimestamp
      : new Date().toISOString();
  for (const pid of ids) {
    liveTelemetryBus.notifyPatient(pid, ts, true);
  }
  return res.status(204).end();
});

app.get(route('/cases/:caseId/telemetry/live'), async (req, res) => {
  try {
    const [caseRecord, access] = await Promise.all([
      caseService.getCase(req.params.caseId),
      getUserPatientAccess(req.user),
    ]);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
    }
    if (!canAccessPatient(access, caseRecord.patientId)) {
      return sendPatientAccessDenied(res);
    }

    res.setHeader('Content-Type', 'text/event-stream');
    res.setHeader('Cache-Control', 'no-cache, no-transform');
    res.setHeader('Connection', 'keep-alive');
    res.setHeader('X-Accel-Buffering', 'no');
    res.flushHeaders?.();
    res.write(': connected\n\n');

    const unsubscribe = liveTelemetryBus.subscribe(caseRecord.patientId, res);

    const keepalive = setInterval(() => {
      if (!res.writableEnded) {
        res.write(': ping\n\n');
      }
    }, 25_000);

    let checkingAccess = false;
    const accessRecheck = setInterval(async () => {
      if (checkingAccess || res.writableEnded) return;
      checkingAccess = true;
      try {
        const currentUser = await getUserFromRequest(req);
        if (!currentUser || currentUser.status !== 'approved') {
          res.end();
          return;
        }
        const currentAccess = await getUserPatientAccess(currentUser);
        if (!canAccessPatient(currentAccess, caseRecord.patientId)) {
          res.end();
        }
      } catch {
        // Fail when access authority is unavailable
        if (!res.writableEnded) res.end();
      } finally {
        checkingAccess = false;
      }
    }, 30_000);
    accessRecheck.unref?.();

    let cleanedUp = false;
    const cleanup = () => {
      if (cleanedUp) return;
      cleanedUp = true;
      clearInterval(keepalive);
      clearInterval(accessRecheck);
      unsubscribe();
    };
    req.on('close', cleanup);
    res.on('close', cleanup);
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error opening live telemetry SSE stream', error as Error);
    if (!res.headersSent) {
      return sendError(res, 502, 'Unable to start live telemetry stream');
    }
  }
});

function isNonDownsampledMetric(metricKey: string): boolean {
  return (
    metricKey.startsWith('SLEEP') ||
    metricKey === 'BLOOD_PRESSURE' ||
    metricKey.startsWith('STEP') ||
    metricKey.includes('CALORIE') ||
    metricKey.startsWith('ACTIVE_ENERGY') ||
    metricKey.startsWith('DISTANCE') ||
    metricKey.startsWith('FLOOR') ||
    metricKey.startsWith('WORKOUT') ||
    metricKey.startsWith('EXERCISE')
  );
}

function extractNumericPointValue(pt: TelemetryPoint): number | null {
  const candidates = [
    pt.fields?.value,
    pt.fields?.bpm,
    pt.fields?.hr,
    pt.fields?.hrv,
    pt.fields?.rmssd,
    pt.fields?.sdnn,
    pt.fields?.spo2,
    pt.fields?.temperature,
    pt.fields?.stress,
  ];
  for (const c of candidates) {
    if (typeof c === 'number' && Number.isFinite(c)) return c;
  }
  for (const v of Object.values(pt.fields ?? {})) {
    if (typeof v === 'number' && Number.isFinite(v)) return v;
  }
  return null;
}

/**
 * Min-Max bucket decimation for dense continuous telemetry series.
 * Preserves local minima and maxima (with original timestamps) socurve shape and outliers remain intact while shrinking large multi-day payloads
 */
function downsampleTelemetryMinMax(
  items: TelemetryPoint[],
  startMs: number,
  endMs: number,
  maxPoints: number,
): TelemetryPoint[] {
  const bucketCount = Math.max(1, Math.floor(maxPoints / 2));
  const spanMs = Math.max(1, endMs - startMs);
  const grouped = new Map<string, TelemetryPoint[]>();
  const passthrough: TelemetryPoint[] = [];

  for (const pt of items) {
    const metricKey = pt.measurement.trim().toUpperCase().replace(/[^A-Z0-9]+/g, '_');
    if (isNonDownsampledMetric(metricKey)) {
      passthrough.push(pt);
      continue;
    }
    const sourceKey =
      pt.tags?.['source-key'] ??
      pt.tags?.source_key ??
      pt.tags?.provider ??
      pt.tags?.source ??
      'default';
    const key = `${metricKey}::${sourceKey}`;
    const list = grouped.get(key);
    if (list) {
      list.push(pt);
    } else {
      grouped.set(key, [pt]);
    }
  }

  const downsampled: TelemetryPoint[] = [];
  for (const series of grouped.values()) {
    if (series.length <= maxPoints) {
      downsampled.push(...series);
      continue;
    }

    const buckets = new Map<
      number,
      { minPt: TelemetryPoint; minVal: number; minTs: number; maxPt: TelemetryPoint; maxVal: number; maxTs: number }
    >();

    for (const pt of series) {
      const tsMs = new Date(pt.timestamp).getTime();
      const val = extractNumericPointValue(pt);
      if (Number.isNaN(tsMs) || val === null) {
        downsampled.push(pt);
        continue;
      }
      const idx = Math.min(
        bucketCount - 1,
        Math.max(0, Math.floor(((tsMs - startMs) / spanMs) * bucketCount)),
      );
      const b = buckets.get(idx);
      if (!b) {
        buckets.set(idx, {
          minPt: pt,
          minVal: val,
          minTs: tsMs,
          maxPt: pt,
          maxVal: val,
          maxTs: tsMs,
        });
      } else {
        if (val < b.minVal) {
          b.minVal = val;
          b.minPt = pt;
          b.minTs = tsMs;
        }
        if (val > b.maxVal) {
          b.maxVal = val;
          b.maxPt = pt;
          b.maxTs = tsMs;
        }
      }
    }

    const sortedBuckets = Array.from(buckets.entries()).sort((a, b) => a[0] - b[0]);
    for (const [, b] of sortedBuckets) {
      if (b.minPt === b.maxPt) {
        downsampled.push(b.minPt);
      } else if (b.minTs <= b.maxTs) {
        downsampled.push(b.minPt, b.maxPt);
      } else {
        downsampled.push(b.maxPt, b.minPt);
      }
    }
  }

  return [...passthrough, ...downsampled].sort(
    (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime(),
  );
}

app.get(route('/cases/:caseId/telemetry'), async (req, res) => {
  const abortController = new AbortController();
  const handleClose = () => {
    if (!res.writableEnded) {
      abortController.abort();
    }
  };
  res.on('close', handleClose);

  try {
    const [caseRecord, access] = await Promise.all([
      caseService.getCase(req.params.caseId),
      getUserPatientAccess(req.user, abortController.signal),
    ]);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
    }
    if (!canAccessPatient(access, caseRecord.patientId)) {
      return sendPatientAccessDenied(res);
    }

    const now = new Date();
    const rawEnd =
      typeof req.query.end === 'string' && req.query.end.trim()
        ? new Date(req.query.end)
        : now;
    const rawStart =
      typeof req.query.start === 'string' && req.query.start.trim()
        ? new Date(req.query.start)
        : new Date(rawEnd.getTime() - 7 * 86400_000);

    if (
      Number.isNaN(rawStart.getTime()) ||
      Number.isNaN(rawEnd.getTime()) ||
      rawStart.getTime() >= rawEnd.getTime()
    ) {
      return sendError(res, 400, 'Invalid start/end time range');
    }

    const rawMaxPoints =
      typeof req.query.maxPoints === 'string' && req.query.maxPoints.trim()
        ? Number.parseInt(req.query.maxPoints, 10)
        : null;
    const maxPoints =
      rawMaxPoints !== null && Number.isFinite(rawMaxPoints) && rawMaxPoints > 0
        ? Math.min(5000, Math.max(200, rawMaxPoints))
        : null;

    const rawItems = await databaseApiClient.getPatientTelemetry(
      caseRecord.patientId,
      rawStart.toISOString(),
      rawEnd.toISOString(),
      abortController.signal,
      maxPoints,
    );

    if (abortController.signal.aborted || res.writableEnded) {
      return;
    }

    const items =
      maxPoints !== null
        ? downsampleTelemetryMinMax(rawItems, rawStart.getTime(), rawEnd.getTime(), maxPoints)
        : rawItems;

    return res.json({
      caseId: caseRecord.caseId,
      patientId: caseRecord.patientId,
      start: rawStart.toISOString(),
      end: rawEnd.toISOString(),
      items,
    });
  } catch (error) {
    if (abortController.signal.aborted) {
      return;
    }
    if (handleAccessControlError(res, error)) return;
    logger.error('Error fetching case telemetry', error as Error);
    return sendError(res, 502, 'Unable to load telemetry from db-lord');
  } finally {
    res.off('close', handleClose);
  }
});

app.post(route('/cases/verify-token'), async (req: Request, res: Response) => {
  const { caseToken } = (req.body ?? {}) as CasesVerifyTokenBody;
  if (typeof caseToken !== 'string' || !caseToken) {
    return sendError(res, 400, 'caseToken is required');
  }

  try {
    const [verification, access] = await Promise.all([
      caseService.verifyCaseToken(caseToken),
      getUserPatientAccess(req.user),
    ]);
    if (!verification) {
      return sendError(res, 401, 'Invalid or expired token', 'INVALID_TOKEN');
    }

    const { caseRecord, patientVerifier } = verification;
    if (!canAccessPatient(access, caseRecord.patientId)) {
      return sendPatientAccessDenied(res);
    }
    if (!patientVerifier) {
      return sendError(
        res,
        409,
        'The patient cannot be verified because the date of birth is unknown',
        'BIRTH_DATE_UNKNOWN',
      );
    }
    return res.json({
      caseId: caseRecord.caseId,
      patientVerifier,
      status: caseRecord.status,
    });
  } catch (error) {
    if (handleAccessControlError(res, error)) return;
    logger.error('Error verifying case token', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.use((_req, res) => {
  return sendError(res, 404, 'Route not found', 'NOT_FOUND');
});

await initializeUsers();
app.listen(config.port, config.listenHost, () => {
  logger.info(
    `Wearables BFF listening on http://localhost:${config.port}${config.apiPrefix}`,
  );
  logger.info(`Using ${config.useMockData ? 'MOCK' : 'REAL'} data`);
  if (!config.useMockData) {
    logger.debug(`Database API URL: ${config.databaseApi.baseUrl}`);
    void syncActiveFhirMappingOnStartup();
  }
});
