import type { Case, Patient } from '@/api/openapi-client';

/** A registered case with its patient, as on the overview page. */
export type OverviewCase = Case & { patient?: Patient };

export type Reading = [seconds: number, value: number];

export type NewestPoint = {
  measurement: string;
  timestamp: string;
  tags?: Record<string, string>;
  fields?: Record<string, unknown>;
  /**
   * Only for the heart rate: the readings of this source in the last hour, at most the newest one
   * per minute, oldest first. Each as [seconds since 1970, value].
   */
  lastHour?: Reading[];
};

export type NewestValuesCase =
  | { caseId: string; status: 'ok'; items: NewestPoint[] }
  | { caseId: string; status: 'not_found' };

/** Answer to `POST /api/cases/newest-values`. */
export type NewestValuesResponse = {
  generatedAt: string;
  cases: NewestValuesCase[];
};

export type FetchNewestValues = (
  caseIds: string[],
  signal: AbortSignal,
) => Promise<NewestValuesResponse>;
