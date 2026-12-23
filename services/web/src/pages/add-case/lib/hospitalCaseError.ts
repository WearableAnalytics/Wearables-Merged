import { ResponseError } from '@/api/openapi-client/runtime';

type ErrorBody = { code?: string; retryAfterSeconds?: number };

const limitMessage = (seconds?: number) => {
  const reached = 'You have reached the limit of 10 different case numbers within an hour.';
  if (!seconds || seconds < 1) return `${reached} Please try again later.`;
  const minutes = Math.ceil(seconds / 60);
  return `${reached} Try again in ${minutes} ${minutes === 1 ? 'minute' : 'minutes'}.`;
};

/** Turns a failed search or creation into a message that says what the user can do. */
export async function describeHospitalCaseError(error: unknown, fallback: string): Promise<string> {
  if (!(error instanceof ResponseError)) return `${fallback} Please check your connection and try again.`;
  // A proxy in front of the backend may answer without JSON.
  const body = ((await error.response.json().catch(() => null)) ?? {}) as ErrorBody;

  switch (error.response.status) {
    case 400:
      return 'This is not a valid case number.';
    case 404:
      return 'No case found for that number.';
    case 429:
      return limitMessage(body.retryAfterSeconds);
    case 502:
      if (body.code === 'HOSPITAL_CASE_INCOMPLETE')
        return 'The hospital system has this case, but its patient data is incomplete.';
      if (body.code === 'HOSPITAL_CASE_AMBIGUOUS')
        return 'The hospital system does not link this case to exactly one patient.';
      return 'The hospital system is not available. Please try again later.';
    case 503:
      return 'Case lookup is temporarily unavailable. Please try again later.';
    case 504:
      return 'The hospital system did not answer in time. Please try again.';
    default:
      return fallback;
  }
}
