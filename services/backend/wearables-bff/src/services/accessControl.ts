import type { Response } from 'express';
import { controlRequest, sendControlError } from '../clients/controlApi.js';
import type { JwtPayload } from '../middleware.js';

export type AccessPolicyMode = 'approved_staff' | 'patient_grants';

export interface UserPatientAccess {
  mode: AccessPolicyMode;
  unrestricted: boolean;
  patientIds: Set<string>;
}

interface RawUserPatientAccess {
  mode: AccessPolicyMode;
  unrestricted: boolean;
  patient_ids?: string[];
}

const normalizePatientId = (value: string): string => value.trim().toLowerCase();

export async function getUserPatientAccess(
  user: JwtPayload | undefined,
  signal?: AbortSignal,
): Promise<UserPatientAccess> {
  if (!user?.userId) {
    return { mode: 'patient_grants', unrestricted: false, patientIds: new Set() };
  }
  if (user.isAdmin) {
    return { mode: 'approved_staff', unrestricted: true, patientIds: new Set() };
  }

  const data = await controlRequest<RawUserPatientAccess>(
    `/access/users/${encodeURIComponent(user.userId)}/patients`,
    'GET',
    undefined,
    signal,
  );
  return {
    mode: data.mode === 'patient_grants' ? 'patient_grants' : 'approved_staff',
    unrestricted: Boolean(data.unrestricted),
    patientIds: new Set(
      Array.isArray(data.patient_ids)
        ? data.patient_ids
            .filter((id): id is string => typeof id === 'string' && id.trim().length > 0)
            .map(normalizePatientId)
        : [],
    ),
  };
}

export function canAccessPatient(
  access: UserPatientAccess,
  patientId: string | null | undefined,
): boolean {
  if (access.unrestricted) return true;
  if (!patientId) return false;
  const normalized = normalizePatientId(patientId);
  if (!normalized) return false;
  return access.patientIds.has(normalized);
}

export function sendPatientAccessDenied(res: Response): Response {
  return res.status(403).json({
    message: 'You do not have access to this patient',
    code: 'PATIENT_ACCESS_DENIED',
  });
}

export function handleAccessControlError(res: Response, error: unknown): boolean {
  return sendControlError(res, error);
}
