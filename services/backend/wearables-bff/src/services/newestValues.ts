import { databaseApiClient, type NewestPoint } from '../clients/databaseApi.js';

export type NewestValuesCase =
  | { caseId: string; status: 'ok'; items: NewestPoint[] }
  | { caseId: string; status: 'not_found' };

const CASES_TTL_MS = 5 * 60_000;

type CaseList = { patientByCase: Map<string, string>; unknown: Set<string>; expiresAt: number };
let caseList: CaseList | undefined;
let loading: Promise<CaseList> | undefined;

/** Reads all cases once, also when several requests need them at the same time. */
const loadCases = () => {
  loading ??= databaseApiClient
    .getCases()
    .then((cases) => {
      caseList = {
        patientByCase: new Map(cases.map((c) => [c.id, c.patient_id])),
        unknown: new Set(),
        expiresAt: Date.now() + CASES_TTL_MS,
      };
      return caseList;
    })
    .finally(() => {
      loading = undefined;
    });
  return loading;
};

/** Remembers the cases for 5 minutes. A case that is not in there yet reloads them once. */
const findPatients = async (caseIds: string[]): Promise<Map<string, string>> => {
  let list = caseList && caseList.expiresAt > Date.now() ? caseList : await loadCases();
  const isNew = (id: string) => !list.patientByCase.has(id) && !list.unknown.has(id);
  if (caseIds.some(isNew)) {
    list = await loadCases();
    // Otherwise every refresh with a deleted case would reload all cases
    caseIds.filter(isNew).forEach((id) => list.unknown.add(id));
  }
  return list.patientByCase;
};

/** The newest vitals of each case, in the given order. Asks db_lord also if no case is left. */
export const getNewestValues = async (
  caseIds: string[],
): Promise<{ generatedAt: string; cases: NewestValuesCase[] }> => {
  const uniqueIds = [...new Set(caseIds)];
  const patientByCase = uniqueIds.length > 0 ? await findPatients(uniqueIds) : new Map<string, string>();
  const patientIds = uniqueIds.flatMap((id) => patientByCase.get(id) ?? []);
  const { generatedAt, itemsByPatient } = await databaseApiClient.getNewestPoints([...new Set(patientIds)]);

  return {
    generatedAt,
    cases: uniqueIds.map((caseId) => {
      const patientId = patientByCase.get(caseId);
      return patientId === undefined
        ? { caseId, status: 'not_found' }
        : { caseId, status: 'ok', items: itemsByPatient.get(patientId) ?? [] };
    }),
  };
};
