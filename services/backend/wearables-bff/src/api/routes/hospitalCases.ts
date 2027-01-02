import { createHmac } from 'node:crypto';
import { Router, type Request, type Response } from 'express';
import { controlRequest, ControlApiError } from '../../clients/controlApi.js';
import { DatabaseApiError } from '../../clients/databaseApi.js';
import { FhirError } from '../../clients/fhirClient.js';
import config from '../../config.js';
import { logger } from '../../logger.js';
import {
  canAccessPatient,
  getUserPatientAccess,
  sendPatientAccessDenied,
} from '../../services/accessControl.js';
import { hospitalCaseService, isValidHospitalCaseId } from '../../services/hospitalCases.js';
import { caseService } from '../../services/index.js';

const router = Router();

const sendError = (res: Response, status: number, message: string, code?: string) =>
  res.status(status).json({ message, code });

/** Logs no error message: db_lord's errors can quote the submitted name and birth date. */
const sendFailure = (res: Response, action: string, error: unknown) => {
  if (error instanceof FhirError) {
    logger.error('hospital_case.failed', { action, code: error.code, reason: error.message });
    return sendError(
      res,
      error.status,
      error.status === 504
        ? 'The hospital system did not answer in time'
        : 'The hospital system did not return a usable case',
      error.code,
    );
  }
  if (error instanceof ControlApiError) {
    logger.error('hospital_case.limit_unavailable', { action, code: error.code });
    return sendError(res, 503, 'Case lookup is temporarily unavailable', 'LOOKUP_LIMIT_UNAVAILABLE');
  }
  logger.error('hospital_case.failed', {
    action,
    errorName: error instanceof Error ? error.name : 'unknown',
    ...(error instanceof DatabaseApiError ? { databaseStatus: error.status } : {}),
  });
  return sendError(res, 500, 'Internal server error');
};

const digest = (value: string) =>
  createHmac('sha256', config.jwtSecret).update(`hospital-case-lookup:${value}`).digest('hex');

/**
 * Allows 10 different case numbers per user and hour, counted in db_lord. Repeats are free.
 * Must run before every lookup. Throws if the limit cannot be checked, so nothing is looked up then.
 */
const admitLookup = async (req: Request, res: Response, hospitalCaseId: string): Promise<boolean> => {
  const userId = req.user?.userId;
  if (!userId) throw new ControlApiError(503, 'USER_MISSING');
  const result = await controlRequest<{ allowed: boolean; retry_after: number }>(
    '/hospital-case-lookups',
    'POST',
    { user_hash: digest(`user:${userId}`), case_hash: digest(`case:${hospitalCaseId}`) },
  );
  if (typeof result?.allowed !== 'boolean' || !Number.isInteger(result.retry_after))
    throw new ControlApiError(503);
  if (result.allowed) return true;
  logger.warn('hospital_case.limit_reached');
  res.setHeader('Retry-After', String(result.retry_after));
  res.status(429).json({
    message: 'Too many different case numbers. Try again later.',
    code: 'HOSPITAL_CASE_LIMIT',
    retryAfterSeconds: result.retry_after,
  });
  return false;
};

const invalidId = (res: Response) =>
  sendError(res, 400, 'Invalid hospital case number', 'INVALID_HOSPITAL_CASE_ID');

router.get('/hospital/cases/:hospitalCaseId', async (req, res) => {
  const id = req.params.hospitalCaseId.trim();
  if (!isValidHospitalCaseId(id)) return invalidId(res);
  try {
    if (!(await admitLookup(req, res, id))) return;
    const access = await getUserPatientAccess(req.user);
    const found = await hospitalCaseService.findHospitalCase(id);
    if (!found) return sendError(res, 404, 'Hospital case not found', 'NOT_FOUND');
    if (!access.unrestricted) {
      const existing = await caseService.findExistingPatientForHospitalCase(found);
      if (existing && !canAccessPatient(access, existing.patientId)) {
        return sendPatientAccessDenied(res);
      }
    }
    // An unknown birth date is left out, not null: the web client turns null into 1 January 1970.
    const { hospitalCaseId, firstName, lastName, birthDate, patientNumber, sex } = found;
    return res.json({ hospitalCaseId, firstName, lastName, birthDate, patientNumber, sex });
  } catch (error) {
    return sendFailure(res, 'lookup', error);
  }
});

router.post('/cases/from-hospital-case', async (req, res) => {
  const { hospitalCaseId } = (req.body ?? {}) as { hospitalCaseId?: unknown };
  if (typeof hospitalCaseId !== 'string' || !hospitalCaseId.trim())
    return sendError(res, 400, 'hospitalCaseId is required');
  const id = hospitalCaseId.trim();
  if (!isValidHospitalCaseId(id)) return invalidId(res);
  try {
    if (!(await admitLookup(req, res, id))) return;
    const access = await getUserPatientAccess(req.user);
    const found = await hospitalCaseService.findHospitalCase(id);
    if (!found) return sendError(res, 404, 'Hospital case not found', 'NOT_FOUND');

    let existingPatient: { patientId: string } | undefined;
    if (!access.unrestricted) {
      existingPatient = await caseService.findExistingPatientForHospitalCase(found);
      if (existingPatient && !canAccessPatient(access, existingPatient.patientId)) {
        return sendPatientAccessDenied(res);
      }
    }

    const result = await caseService.createCaseFromHospital(id, found);
    if (!result) return sendError(res, 404, 'Hospital case not found', 'NOT_FOUND');
    const { created, caseRecord } = result;

    if (!access.unrestricted) {
      if (!created && !canAccessPatient(access, caseRecord.patientId)) {
        return sendPatientAccessDenied(res);
      }
      // Direct Access when a restricted practitioner enrolls a brand-new patient/case
      if (created && !existingPatient && req.user?.userId && !canAccessPatient(access, caseRecord.patientId)) {
        await controlRequest('/access/grants', 'POST', {
          user_id: req.user.userId,
          patient_id: caseRecord.patientId,
          granted_by: req.user.userId,
          expires_at: null,
        });
      }
    }

    return res.status(created ? 201 : 200).json({
      patientId: caseRecord.patientId,
      caseId: caseRecord.caseId,
      caseToken: caseRecord.caseToken ?? 'case-token-not-set',
    });
  } catch (error) {
    return sendFailure(res, 'create', error);
  }
});

export default router;
