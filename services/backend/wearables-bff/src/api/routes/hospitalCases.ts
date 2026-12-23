import { Router, type Response } from 'express';
import { DatabaseApiError } from '../../clients/databaseApi.js';
import { FhirError } from '../../clients/fhirClient.js';
import { logger } from '../../logger.js';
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
  logger.error('hospital_case.failed', {
    action,
    errorName: error instanceof Error ? error.name : 'unknown',
    ...(error instanceof DatabaseApiError ? { databaseStatus: error.status } : {}),
  });
  return sendError(res, 500, 'Internal server error');
};

const invalidId = (res: Response) =>
  sendError(res, 400, 'Invalid hospital case number', 'INVALID_HOSPITAL_CASE_ID');

router.get('/hospital/cases/:hospitalCaseId', async (req, res) => {
  const id = req.params.hospitalCaseId.trim();
  if (!isValidHospitalCaseId(id)) return invalidId(res);
  try {
    const found = await hospitalCaseService.findHospitalCase(id);
    if (!found) return sendError(res, 404, 'Hospital case not found', 'NOT_FOUND');
    // An unknown birth date is left out, not null: the web client turns null into 1 January 1970.
    const { hospitalCaseId, firstName, lastName, birthDate } = found;
    return res.json({ hospitalCaseId, firstName, lastName, birthDate });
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
    const result = await caseService.createCaseFromHospital(id);
    if (!result) return sendError(res, 404, 'Hospital case not found', 'NOT_FOUND');
    const { created, caseRecord } = result;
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
