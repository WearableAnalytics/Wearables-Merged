import config from '../config.js';
import {
  databaseApiClient,
  DatabaseApiError,
  type Patient as DbPatient,
} from '../clients/databaseApi.js';
import * as mockData from '../mockData.js';
import type {
  CaseStatusEnum,
  Patient,
} from '../api/openapi-client/models/index.js';
import { hospitalCaseService, type HospitalCaseRecord } from './hospitalCases.js';
import { tokenService } from './tokenService.js';
import { logger } from '../logger.js';

export interface CaseCreationResult {
  created: boolean;
  caseRecord: {
    caseId: string;
    patientId: string;
    hospitalCaseId?: string;
    status: CaseStatusEnum;
    caseToken?: string | null;
  };
}

const activeCaseStatuses = new Set([
  'active',
  'ongoing',
  'planned',
  'in_progress',
  'in-progress',
  'open',
  'pending',
]);

const inactiveCaseStatuses = new Set([
  'inactive',
  'closed',
  'completed',
  'done',
  'cancelled',
  'canceled',
  'archived',
  'resolved',
]);

const normalizeCaseStatus = (status?: string): CaseStatusEnum => {
  const normalizedStatus = (status ?? '').trim().toLowerCase();

  if (activeCaseStatuses.has(normalizedStatus)) {
    return 'active';
  }

  if (inactiveCaseStatuses.has(normalizedStatus)) {
    return 'inactive';
  }

  if (normalizedStatus.includes('active')) {
    return normalizedStatus.startsWith('in') ? 'inactive' : 'active';
  }

  logger.warn('Unknown case status from database, defaulting to inactive', {
    status,
  });
  return 'inactive';
};

/** Full years; undefined without a valid date of birth. */
export function ageOn(day: Date, dob?: string): number | undefined {
  const [year, month, date] = (dob ?? '').slice(0, 10).split('-').map(Number);
  if (!year || !month || !date) return undefined;
  const hadBirthday = day.getUTCMonth() + 1 > month || (day.getUTCMonth() + 1 === month && day.getUTCDate() >= date);
  const age = day.getUTCFullYear() - year - (hadBirthday ? 0 : 1);
  return age >= 0 && age < 130 ? age : undefined;
}

class PatientService {
  async listPatients(): Promise<Patient[]> {
    if (config.useMockData) {
      return mockData.listPatients();
    }

    try {
      const patients = await databaseApiClient.getPatients();
      return patients.map((p) => ({
        patientId: p.id,
        firstName: p.name.split(' ')[0] || '',
        lastName: p.name.split(' ').slice(1).join(' ') || '',
        birthDate: p.dob ? new Date(p.dob) : null,
      }));
    } catch (error) {
      logger.error('Error fetching patients from API', error as Error);
      throw new Error('Failed to fetch patients');
    }
  }

  async getPatient(patientId: string): Promise<Patient | undefined> {
    if (config.useMockData) {
      return mockData.findPatient(patientId);
    }

    try {
      const patient = await databaseApiClient.getPatient(patientId);
      return {
        patientId: patient.id,
        firstName: patient.name.split(' ')[0] || '',
        lastName: patient.name.split(' ').slice(1).join(' ') || '',
        birthDate: patient.dob ? new Date(patient.dob) : null,
      };
    } catch (error) {
      logger.error(`Error fetching patient ${patientId}`, error as Error);
      return undefined;
    }
  }

  /** Whether the dashboards would show this patient to the user. Throws if that is not known. */
  async mayView(patientId: string, userId: string): Promise<boolean> {
    return config.useMockData || databaseApiClient.mayView(patientId, userId);
  }

  /** As recorded; what is unknown is left out. */
  async getAgeAndSex(patientId: string): Promise<{ age?: number; sex?: 'female' | 'male' }> {
    if (config.useMockData) return {};
    try {
      const { dob, sex } = await databaseApiClient.getPatient(patientId);
      return { age: ageOn(new Date(), dob), sex: sex === 'female' || sex === 'male' ? sex : undefined };
    } catch (error) {
      logger.error(`Error fetching age and sex of patient ${patientId}`, error as Error);
      return {};
    }
  }

  async getPatientCases(patientId: string) {
    if (config.useMockData) {
      return mockData.casesForPatient(patientId);
    }

    try {
      const cases = await databaseApiClient.getPatientCases(patientId);
      return cases.map((c) => ({
        caseId: c.id,
        patientId: c.patient_id,
        hospitalCaseId: c.hospital_case_id ?? undefined,
        status: normalizeCaseStatus(c.status),
        caseToken: null,
      }));
    } catch (error) {
      logger.error(
        `Error fetching cases for patient ${patientId}`,
        error as Error,
      );
      throw new Error('Failed to fetch patient cases');
    }
  }
}

class CaseService {
  async listCases() {
    if (config.useMockData) {
      return mockData.listCases();
    }

    try {
      const cases = await databaseApiClient.getCases();
      return cases.map((c) => ({
        caseId: c.id,
        patientId: c.patient_id,
        hospitalCaseId: c.hospital_case_id ?? undefined,
        status: normalizeCaseStatus(c.status),
        caseToken: null,
      }));
    } catch (error) {
      logger.error('Error fetching cases from API', error as Error);
      throw new Error('Failed to fetch cases');
    }
  }

  async getCase(caseId: string) {
    if (config.useMockData) {
      return mockData.findCase(caseId);
    }

    try {
      const caseData = await databaseApiClient.getCase(caseId);
      const caseToken = tokenService.generateCaseToken(
        caseData.id,
        caseData.patient_id,
      );
      return {
        caseId: caseData.id,
        patientId: caseData.patient_id,
        hospitalCaseId: caseData.hospital_case_id ?? undefined,
        status: normalizeCaseStatus(caseData.status),
        caseToken,
      };
    } catch (error) {
      logger.error(`Error fetching case ${caseId}`, error as Error);
      return undefined;
    }
  }

  async createCaseFromHospital(
    hospitalCaseId: string,
  ): Promise<CaseCreationResult | undefined> {
    if (config.useMockData) {
      return mockData.createCaseFromHospital(hospitalCaseId);
    }

    const hospitalCase = await hospitalCaseService.findHospitalCase(hospitalCaseId);
    if (!hospitalCase) {
      return undefined;
    }

    const patient = await this.findOrCreatePatient(hospitalCase);

    // A patient has one active case. It is reused with its own number, also when another one was entered.
    const { created, case: caseData } = await databaseApiClient.getOrCreateActiveCase(
      patient.id,
      hospitalCaseId,
    );

    return {
      created,
      caseRecord: {
        caseId: caseData.id,
        patientId: caseData.patient_id,
        hospitalCaseId: caseData.hospital_case_id ?? undefined,
        status: normalizeCaseStatus(caseData.status),
        caseToken: tokenService.generateCaseToken(caseData.id, caseData.patient_id),
      },
    };
  }

  /** Matches by charite_id only. Two patients can share a name. */
  private async findOrCreatePatient(hospitalCase: HospitalCaseRecord): Promise<DbPatient> {
    const existing = await databaseApiClient.findPatientByChariteId(hospitalCase.chariteId);
    if (existing) return existing;
    try {
      return await databaseApiClient.createPatient({
        charite_id: hospitalCase.chariteId,
        // The platform splits names at the first space, so only the first given name is stored.
        name: [hospitalCase.firstName.split(' ')[0], hospitalCase.lastName].filter(Boolean).join(' '),
        ...(hospitalCase.sex ? { sex: hospitalCase.sex } : {}),
        ...(hospitalCase.birthDate ? { dob: hospitalCase.birthDate } : {}),
      });
    } catch (error) {
      // A parallel request created the same patient first.
      if (error instanceof DatabaseApiError && error.status === 409) {
        const created = await databaseApiClient.findPatientByChariteId(hospitalCase.chariteId);
        if (created) return created;
      }
      throw error;
    }
  }

  async verifyCaseToken(caseToken: string) {
    if (config.useMockData) {
      return mockData.verifyCaseToken(caseToken);
    }

    try {
      const tokenPayload = tokenService.verifyCaseToken(caseToken);
      if (!tokenPayload) {
        return undefined;
      }

      const caseRecord = await databaseApiClient.getCase(tokenPayload.caseId);
      if (!caseRecord) {
        return undefined;
      }

      const dbPatient = await databaseApiClient.getPatient(
        caseRecord.patient_id,
      );
      if (!dbPatient) {
        return undefined;
      }

      const patientVerifier = mockData.buildPatientVerifier({
        patientId: dbPatient.id,
        firstName: dbPatient.name.split(' ')[0] || '',
        lastName: dbPatient.name.split(' ').slice(1).join(' ') || '',
        birthDate: dbPatient.dob ? new Date(dbPatient.dob) : null,
      });

      return {
        caseRecord: {
          caseId: caseRecord.id,
          patientId: caseRecord.patient_id,
          status: normalizeCaseStatus(caseRecord.status),
          caseToken,
        },
        patientVerifier,
      };
    } catch (error) {
      logger.error('Error verifying case token', error as Error);
      return undefined;
    }
  }
}

export const patientService = new PatientService();
export const caseService = new CaseService();
