import { createHash } from 'node:crypto';
import config from '../config.js';
import {
  FhirClient,
  FhirError,
  type FhirEncounter,
  type FhirPatient,
} from '../clients/fhirClient.js';
import { logger } from '../logger.js';
import * as mockData from '../mockData.js';

export interface HospitalCaseRecord {
  hospitalCaseId: string;
  firstName: string;
  lastName: string;
  /** YYYY-MM-DD. Undefined when missing or only partly known; it is never filled in. */
  birthDate?: string;
  sex?: 'female' | 'male' | 'other';
  patientNumber: string;
  /** Identifies the patient in db_lord (patients.charite_id). */
  chariteId: string;
}

export interface FhirLookupOptions {
  caseIdSystem: string;
  patientIdSystem: string;
}

const CONTACT_LEVEL_SYSTEM = 'http://fhir.de/CodeSystem/Kontaktebene';
const HOSPITAL_LEVEL = 'einrichtungskontakt';

// Fixed: changing the namespace or the name format would detach existing patients from
// their hospital record. uuid5(NAMESPACE_URL, "https://github.com/WearableAnalytics/Wearables-Merged/hospital-patient")
const PATIENT_NAMESPACE = '8f3be997-7982-58d1-8e12-28efa54e0b5b';
const UUID_PATTERN = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

const uuidV5 = (namespace: string, name: string): string => {
  const hash = createHash('sha1')
    .update(Buffer.from(namespace.replaceAll('-', ''), 'hex'))
    .update(name, 'utf8')
    .digest()
    .subarray(0, 16);
  hash[6] = (hash[6] & 0x0f) | 0x50;
  hash[8] = (hash[8] & 0x3f) | 0x80;
  return hash.toString('hex').replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, '$1-$2-$3-$4-$5');
};

/** The patient number itself if it is a UUID, otherwise UUIDv5 of "<system>|<number>". */
export const toChariteId = (system: string, patientNumber: string): string =>
  UUID_PATTERN.test(patientNumber)
    ? patientNumber.toLowerCase()
    : uuidV5(PATIENT_NAMESPACE, `${system}|${patientNumber}`);

/** Letters, digits and . _ / - only. Commas, pipes and wildcards could match more than one case. */
export const isValidHospitalCaseId = (value: string): boolean =>
  /^[\p{L}\p{N}._/-]{1,64}$/u.test(value);

const parseBirthDate = (value?: string): string | undefined => {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return undefined;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value) ? value : undefined;
};

const parseSex = (gender?: string): HospitalCaseRecord['sex'] =>
  gender === 'female' || gender === 'male' || gender === 'other' ? gender : undefined;

const parseName = (patient: FhirPatient) => {
  const names = (patient.name ?? []).filter((name) => name.use !== 'old' && name.use !== 'maiden');
  const name =
    names.find((n) => n.use === 'official') ?? names.find((n) => n.use === 'usual') ?? names[0];
  const firstName = (name?.given ?? []).join(' ').trim();
  const lastName = name?.family?.trim() ?? '';
  if (firstName || lastName) return { firstName, lastName };
  const [first = '', ...rest] = (name?.text ?? '').trim().split(/\s+/);
  return { firstName: first, lastName: rest.join(' ') };
};

const isHospitalLevel = (encounter: FhirEncounter) =>
  (encounter.type ?? []).some((type) =>
    type.coding?.some((c) => c.system === CONTACT_LEVEL_SYSTEM && c.code === HOSPITAL_LEVEL),
  );

/** The id from "Patient/1", "https://server/fhir/Patient/1" or ".../Patient/1/_history/2". */
const patientIdOf = (encounter: FhirEncounter): string | undefined =>
  encounter.subject?.reference?.match(/(?:^|\/)Patient\/([^/]+)(?:\/_history\/[^/]+)?$/)?.[1];

/** The id of a relative reference only: the login must not go to an address taken from a response. */
const relativePatientIdOf = (encounter: FhirEncounter): string | undefined =>
  encounter.subject?.reference?.match(/^Patient\/((?=.*[A-Za-z0-9])[A-Za-z0-9.-]{1,64})$/)?.[1];

/**
 * The only place that knows where a hospital stores its case number, here
 * Encounter.identifier. Some servers may keep it on Account instead.
 */
export async function lookupFhirCase(
  client: FhirClient,
  { caseIdSystem, patientIdSystem }: FhirLookupOptions,
  hospitalCaseId: string,
): Promise<HospitalCaseRecord | undefined> {
  const deadline = client.startDeadline();
  const found = await client.searchEncountersByIdentifier(caseIdSystem, hospitalCaseId, deadline);
  const matches = found.encounters.filter(
    (encounter) =>
      encounter.status !== 'entered-in-error' &&
      encounter.identifier?.some((i) => i.system === caseIdSystem && i.value === hospitalCaseId),
  );
  if (matches.length === 0) {
    if (found.encounters.length > 0)
      logger.warn('hospital_case.fhir.unusable_matches', { count: found.encounters.length });
    return undefined;
  }

  if (new Set(matches.map(patientIdOf).filter(Boolean)).size > 1)
    throw new FhirError('HOSPITAL_CASE_AMBIGUOUS', 'The case number belongs to different patients');

  const encounter = matches.find(isHospitalLevel) ?? matches[0];
  const patientId = patientIdOf(encounter);
  let patient = patientId ? found.patients.find((p) => p.id === patientId) : undefined;
  if (!patient) {
    // Some servers leave the patient out although _include asks for it.
    const relativeId = relativePatientIdOf(encounter);
    patient = relativeId ? await client.readPatient(relativeId, deadline) : undefined;
  }
  if (!patient)
    throw new FhirError('HOSPITAL_CASE_INCOMPLETE', 'The FHIR server returned the case without its patient');

  const patientNumbers = new Set(
    (patient.identifier ?? [])
      .filter((i) => i.system === patientIdSystem && i.use !== 'old' && i.value)
      .map((i) => i.value as string),
  );
  if (patientNumbers.size > 1)
    throw new FhirError('HOSPITAL_CASE_AMBIGUOUS', 'The patient has several patient numbers');
  const [patientNumber] = patientNumbers;
  if (!patientNumber)
    throw new FhirError('HOSPITAL_CASE_INCOMPLETE', 'The patient has no patient number');

  const { firstName, lastName } = parseName(patient);
  if (!firstName && !lastName)
    throw new FhirError('HOSPITAL_CASE_INCOMPLETE', 'The patient has no name');

  return {
    hospitalCaseId,
    firstName,
    lastName,
    birthDate: parseBirthDate(patient.birthDate),
    sex: parseSex(patient.gender),
    patientNumber,
    chariteId: toChariteId(patientIdSystem, patientNumber),
  };
}

const lookupMockCase = (hospitalCaseId: string): HospitalCaseRecord | undefined => {
  const found = mockData.findHospitalCase(hospitalCaseId);
  return (
    found && {
      hospitalCaseId: found.hospitalCaseId,
      firstName: found.firstName,
      lastName: found.lastName,
      birthDate: found.birthDate.toISOString().slice(0, 10),
      patientNumber: found.uuid,
      chariteId: found.uuid,
    }
  );
};

const { fhir } = config;
const fhirClient = fhir && new FhirClient(fhir);

export const hospitalCaseService = {
  /** Undefined when there is no such case. Throws FhirError; never falls back to the mock list. */
  async findHospitalCase(hospitalCaseId: string): Promise<HospitalCaseRecord | undefined> {
    return fhir && fhirClient
      ? lookupFhirCase(fhirClient, fhir, hospitalCaseId)
      : lookupMockCase(hospitalCaseId);
  },
};
