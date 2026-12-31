import { API_BASE_PATH, defaultApi } from '@/api/defaultApi';
import { dispatchSessionExpiredEvent } from '@/lib/authSession';
import type { NewestValuesResponse, OverviewCase } from './types';

const AVAILABILITY_TIMEOUT_MS = 10_000;

/** All registered cases, each with its patient. */
export async function fetchCases(): Promise<OverviewCase[]> {
  const [cases, patients] = await Promise.all([defaultApi.casesGet(), defaultApi.patientsGet()]);
  const patientById = new Map(patients.map((patient) => [patient.patientId, patient]));
  return cases.map((item) => ({ ...item, patient: patientById.get(item.patientId) }));
}

async function post(caseIds: string[], signal: AbortSignal): Promise<Response> {
  const response = await fetch(`${API_BASE_PATH}/cases/newest-values`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ caseIds }),
    signal,
  });
  if (response.status === 401) dispatchSessionExpiredEvent();
  return response;
}

export async function fetchNewestValues(
  caseIds: string[],
  signal: AbortSignal,
): Promise<NewestValuesResponse> {
  const response = await post(caseIds, signal);
  if (!response.ok) throw new Error(`The server answered ${response.status}`);
  return (await response.json()) as NewestValuesResponse;
}

/**
 * Whether the server has the patient overview switched on. Only "not found" means no: without an
 * answer, the overlay itself says that the connection is lost.
 */
export async function isPatientOverviewEnabled(): Promise<boolean> {
  try {
    return (await post([], AbortSignal.timeout(AVAILABILITY_TIMEOUT_MS))).status !== 404;
  } catch {
    return true;
  }
}
