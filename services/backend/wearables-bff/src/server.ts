import cors from 'cors';
import express, { Request, Response } from 'express';
import config from './config.js';
import authRouter from './api/routes/auth.js';
import extractionRouter from './api/routes/extraction.js';
import apiTokensRouter from './api/routes/apiTokens.js';
import fhirMappingRouter from './api/routes/fhirMapping.js';
import {
  auth,
  requestLogger,
  admitHttpRequest,
  requireCommandOrigin,
} from './middleware.js';
import { logger } from './logger.js';
import { initializeUsers } from './services/userStore.js';
import {
  patientService,
  caseService,
  hospitalCaseService,
} from './services/index.js';
import { databaseApiClient } from './clients/databaseApi.js';
import { liveTelemetryBus } from './services/liveTelemetryBus.js';
import type {
  CasesFromHospitalCasePostRequest,
  CasesVerifyTokenPostRequest,
} from './api/openapi-client/models/index.js';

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

type CasesFromHospitalCaseBody = CasesFromHospitalCasePostRequest;
type CasesVerifyTokenBody = CasesVerifyTokenPostRequest;

app.get(route('/health'), (_req, res) => {
  res.json({ status: 'ok' });
});

// Has its own auth: researcher/admin session or a personal API token.
app.use(route('/extraction'), extractionRouter);

app.use(config.apiPrefix, auth.required);

// Personal export API tokens: researchers manage their own, admins can revoke any.
app.use(config.apiPrefix, apiTokensRouter);
app.use(config.apiPrefix, fhirMappingRouter);

app.use(config.apiPrefix, auth.practitionerOrAdmin);

app.get(route('/hospital/cases/:hospitalCaseId'), async (req, res) => {
  try {
    const hospitalCase = await hospitalCaseService.findHospitalCase(
      req.params.hospitalCaseId,
    );
    if (!hospitalCase) {
      return sendError(res, 404, 'Hospital case not found', 'NOT_FOUND');
    }

    return res.json(hospitalCase);
  } catch (error) {
    logger.error('Error fetching Hospital case', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/patients'), async (_req, res) => {
  try {
    const patients = await patientService.listPatients();
    return res.json(patients);
  } catch (error) {
    logger.error('Error listing patients', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/patients/:patientId'), async (req, res) => {
  try {
    const patient = await patientService.getPatient(req.params.patientId);
    if (!patient) {
      return sendError(res, 404, 'Patient not found', 'NOT_FOUND');
    }

    return res.json(patient);
  } catch (error) {
    logger.error('Error fetching patient', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/patients/:patientId/cases'), async (req, res) => {
  try {
    const patient = await patientService.getPatient(req.params.patientId);
    if (!patient) {
      return sendError(res, 404, 'Patient not found', 'NOT_FOUND');
    }

    const cases = await patientService.getPatientCases(req.params.patientId);
    return res.json(cases);
  } catch (error) {
    logger.error('Error fetching patient cases', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/cases'), async (_req, res) => {
  try {
    const cases = await caseService.listCases();
    return res.json(cases);
  } catch (error) {
    logger.error('Error listing cases', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/cases/:caseId'), async (req, res) => {
  try {
    const caseRecord = await caseService.getCase(req.params.caseId);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
    }

    return res.json(caseRecord);
  } catch (error) {
    logger.error('Error fetching case', error as Error);
    return sendError(res, 500, 'Internal server error');
  }
});

app.get(route('/cases/:caseId/telemetry/latest'), async (req, res) => {
  try {
    const caseRecord = await caseService.getCase(req.params.caseId);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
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
    const caseRecord = await caseService.getCase(req.params.caseId);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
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

    req.on('close', () => {
      clearInterval(keepalive);
      unsubscribe();
    });
  } catch (error) {
    logger.error('Error opening live telemetry SSE stream', error as Error);
    if (!res.headersSent) {
      return sendError(res, 502, 'Unable to start live telemetry stream');
    }
  }
});

app.get(route('/cases/:caseId/telemetry'), async (req, res) => {
  const abortController = new AbortController();
  const handleClose = () => {
    if (!res.writableEnded) {
      abortController.abort();
    }
  };
  res.on('close', handleClose);

  try {
    const caseRecord = await caseService.getCase(req.params.caseId);
    if (!caseRecord) {
      return sendError(res, 404, 'Case not found', 'NOT_FOUND');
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

    const items = await databaseApiClient.getPatientTelemetry(
      caseRecord.patientId,
      rawStart.toISOString(),
      rawEnd.toISOString(),
      abortController.signal,
    );

    if (abortController.signal.aborted || res.writableEnded) {
      return;
    }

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
    logger.error('Error fetching case telemetry', error as Error);
    return sendError(res, 502, 'Unable to load telemetry from db-lord');
  } finally {
    res.off('close', handleClose);
  }
});

app.post(
  route('/cases/from-hospital-case'),
  async (req: Request, res: Response) => {
    const { hospitalCaseId } = (req.body ?? {}) as CasesFromHospitalCaseBody;
    if (typeof hospitalCaseId !== 'string' || !hospitalCaseId) {
      return sendError(res, 400, 'hospitalCaseId is required');
    }

    try {
      const creationResult =
        await caseService.createCaseFromHospital(hospitalCaseId);
      if (!creationResult) {
        return sendError(res, 404, 'Hospital case not found', 'NOT_FOUND');
      }

      const { created, caseRecord } = creationResult;
      const payload = {
        patientId: caseRecord.patientId,
        caseId: caseRecord.caseId,
        caseToken: caseRecord.caseToken ?? 'case-token-not-set',
      };

      return res.status(created ? 201 : 200).json(payload);
    } catch (error) {
      logger.error('Error creating case from Hospital', error as Error);
      return sendError(res, 500, 'Internal server error');
    }
  },
);

app.post(route('/cases/verify-token'), async (req: Request, res: Response) => {
  const { caseToken } = (req.body ?? {}) as CasesVerifyTokenBody;
  if (typeof caseToken !== 'string' || !caseToken) {
    return sendError(res, 400, 'caseToken is required');
  }

  try {
    const verification = await caseService.verifyCaseToken(caseToken);
    if (!verification) {
      return sendError(res, 401, 'Invalid or expired token', 'INVALID_TOKEN');
    }

    const { caseRecord, patientVerifier } = verification;
    return res.json({
      caseId: caseRecord.caseId,
      patientVerifier,
      status: caseRecord.status,
    });
  } catch (error) {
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
  }
});
