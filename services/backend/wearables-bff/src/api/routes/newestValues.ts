import { Router } from 'express';
import { DatabaseApiError } from '../../clients/databaseApi.js';
import config from '../../config.js';
import { logger } from '../../logger.js';
import { getNewestValues } from '../../services/newestValues.js';

const MAX_CASES = 64;
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

const router = Router();

/** Newest vitals of several cases, for the "Patient overview". An empty list only checks if it is available. */
router.post('/cases/newest-values', async (req, res) => {
  const { caseIds } = (req.body ?? {}) as { caseIds?: unknown };
  if (
    !Array.isArray(caseIds) ||
    caseIds.length > MAX_CASES ||
    !caseIds.every((id): id is string => typeof id === 'string' && UUID.test(id))
  )
    return res
      .status(400)
      .json({ message: `caseIds must be a list of up to ${MAX_CASES} case IDs`, code: 'INVALID_CASE_IDS' });

  const notEnabled = () => res.status(404).json({ message: 'Newest values are not enabled', code: 'NOT_ENABLED' });
  if (config.useMockData) return notEnabled();
  try {
    return res.json(await getNewestValues(caseIds));
  } catch (error) {
    if (error instanceof DatabaseApiError && error.status === 404) return notEnabled();
    // No error message: db_lord's errors can quote the request
    logger.error('newest_values.failed', {
      errorName: error instanceof Error ? error.name : 'unknown',
      ...(error instanceof DatabaseApiError ? { databaseStatus: error.status } : {}),
    });
    return res
      .status(503)
      .json({ message: 'Newest values are temporarily unavailable', code: 'NEWEST_VALUES_UNAVAILABLE' });
  }
});

export default router;
