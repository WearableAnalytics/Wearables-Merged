import {
  Configuration,
  CasesApi,
  HospitalCasesApi,
  PatientsApi,
} from './openapi-client';
import type { Middleware } from './openapi-client';
import { dispatchSessionExpiredEvent } from '@/lib/authSession';
import { appRuntimeConfig } from '@/config/runtimeConfig';

const normalizeApiBasePath = (rawBasePath: string) => {
  const trimmed = rawBasePath.replace(/\/$/, '') || '/';

  if (!import.meta.env.DEV) {
    return trimmed;
  }

  try {
    const url = new URL(trimmed);
    const isLocalHost =
      url.hostname === 'localhost' || url.hostname === '127.0.0.1';
    if (isLocalHost) {
      return url.pathname.replace(/\/$/, '') || '/';
    }
  } catch {
    return trimmed;
  }

  return trimmed;
};

// Shared configuration for all generated API classes.
export const API_BASE_PATH = normalizeApiBasePath(appRuntimeConfig.apiBaseUrl);

export type NonAdminRole = 'practitioner' | 'researcher';
export type AccessRequestType = 'admin' | NonAdminRole;

export type FhirMetricEntry = {
  key: string;
  rawType: string;
  code: string;
  system: string;
  display: string;
  text: string;
  canonicalUnit: string;
  valueSystem: string;
};

export type FhirMappingCategory = {
  category: string;
  path: string;
  metrics: FhirMetricEntry[];
};

export type AdminFhirMappingResponse = {
  online: boolean;
  error?: string;
  mapping: {
    mappingPath: string;
    artifactVersion: string;
    imageVersion?: string;
    mappingContentHash?: string;
    numericContract: string;
    validationFrequency: number;
    rawYaml: string;
    categories: FhirMappingCategory[];
  } | null;
  stats: {
    mappedCount: number;
    dlqCount: number;
    validationFailedCount: number;
    warningCount?: number;
    recentErrors: Array<{
      id?: string;
      timestamp: string;
      stage: string;
      error: string;
      preview: string;
    }>;
    recentWarnings?: Array<{
      id?: string;
      timestamp: string;
      logger: string;
      message: string;
    }>;
  } | null;
};

export type FhirDryRunResponse = {
  ok: boolean;
  isDlq: boolean;
  result: string;
};

export type FhirMappingVersionItem = {
  id: string;
  version: string;
  imageVersion?: string;
  artifactVersion: string;
  numericContract: string;
  sourceOfTruth: string;
  syncedAt: string | null;
  metricCount: number;
  rawYaml: string;
  isActive: boolean;
};

export type AdminFhirMappingVersionsResponse = {
  activeVersion: string | null;
  versions: FhirMappingVersionItem[];
};

export type LoincSearchResult = {
  code: string;
  display: string;
  component: string;
};

/** Personal export API token. The token itself is only returned once, on creation. */
export type ApiToken = {
  id: string;
  name: string;
  token_hint: string;
  owner_email: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
};

export const isDirectAuthResponse = (data: unknown): boolean =>
  Boolean(
    data &&
      typeof data === 'object' &&
      'authenticated' in data &&
      (data as { authenticated?: unknown }).authenticated === true,
  );

const handleUnauthorizedStatus = (status: number) => {
  if (status === 401) {
    dispatchSessionExpiredEvent();
  }
};

const fetchWithAuthHandling: typeof fetch = async (input, init) => {
  const response = await fetch(input, init);
  handleUnauthorizedStatus(response.status);
  return response;
};

const authMiddleware: Middleware = {
  post: async ({ response }) => {
    handleUnauthorizedStatus(response.status);
    return response;
  },
};

const sharedConfig = new Configuration({
  basePath: API_BASE_PATH,
  credentials: 'include',
  middleware: [authMiddleware],
});

export class DefaultApi {
  private casesApi = new CasesApi(sharedConfig);
  private hospitalCasesApi = new HospitalCasesApi(sharedConfig);
  private patientsApi = new PatientsApi(sharedConfig);

  // Auth (custom)
  login = async (email: string) => {
    const response = await fetchWithAuthHandling(`${API_BASE_PATH}/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ email }),
    });
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const errorCode = (data && (data.code ?? data.errorCode)) as
        | string
        | undefined;
      const message =
        errorCode === 'ACCOUNT_DENIED'
          ? 'Unable to log in. Please contact support.'
          : ((data && (data.message ?? data.error)) ??
            (response.status === 404
              ? 'This email is not registered. Please sign up first.'
              : 'Unable to log in.'));
      const error = new Error(message) as Error & {
        status?: number;
        redirectToSignup?: boolean;
        code?: string;
      };
      error.status = response.status;
      error.code = (data && (data.code ?? data.errorCode)) as
        | string
        | undefined;
      if ((data as { redirectToSignup?: boolean }).redirectToSignup) {
        error.redirectToSignup = true;
      }
      throw error;
    }

    return data;
  };

  register = async (email: string, role: NonAdminRole) => {
    const response = await fetchWithAuthHandling(`${API_BASE_PATH}/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ email, role }),
    });
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const errorCode = (data && (data.code ?? data.errorCode)) as
        | string
        | undefined;
      const message =
        errorCode === 'ACCOUNT_DENIED'
          ? 'Unable to submit request. Please contact support.'
          : ((data && (data.message ?? data.error)) ??
            (response.status === 409
              ? 'This email is already registered. Please log in instead.'
              : 'Unable to register.'));
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  me = async () => {
    const response = await fetchWithAuthHandling(`${API_BASE_PATH}/me`, {
      method: 'GET',
      credentials: 'include',
    });
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (response.status === 401) {
      return null;
    }

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to load session.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return (data as { user?: unknown }).user ?? null;
  };

  logout = async () => {
    const response = await fetchWithAuthHandling(`${API_BASE_PATH}/logout`, {
      method: 'POST',
      credentials: 'include',
    });

    if (!response.ok) {
      const data = await response
        .json()
        .catch(() => ({}) as Record<string, unknown>);
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to log out.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return response.json().catch(() => ({}) as Record<string, unknown>);
  };

  requestAdminAccess = async () => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/request-admin`,
      {
        method: 'POST',
        credentials: 'include',
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ??
        'Unable to request admin access.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  requestRoleAccess = async (role: NonAdminRole) => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/request-role`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ role }),
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ??
        'Unable to request role access.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  private apiTokenRequest = async <T>(
    path: string,
    fallbackMessage: string,
    init: RequestInit = {},
  ): Promise<T> => {
    const response = await fetchWithAuthHandling(`${API_BASE_PATH}${path}`, {
      credentials: 'include',
      ...init,
      headers: init.body ? { 'Content-Type': 'application/json' } : undefined,
    });
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message = (data && (data.message ?? data.error)) ?? fallbackMessage;
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data as T;
  };

  listMyApiTokens = () =>
    this.apiTokenRequest<ApiToken[]>(
      '/researcher/api-tokens',
      'Unable to load your API tokens.',
    );

  createApiToken = (name: string) =>
    this.apiTokenRequest<ApiToken & { token: string }>(
      '/researcher/api-tokens',
      'Unable to create the API token.',
      {
        method: 'POST',
        body: JSON.stringify({ name }),
      },
    );

  revokeMyApiToken = (tokenId: string) =>
    this.apiTokenRequest<ApiToken>(
      `/researcher/api-tokens/${encodeURIComponent(tokenId)}/revoke`,
      'Unable to revoke the API token.',
      { method: 'POST' },
    );

  listAllApiTokens = () =>
    this.apiTokenRequest<ApiToken[]>(
      '/admin/api-tokens',
      'Unable to load API tokens.',
    );

  adminRevokeApiToken = (tokenId: string) =>
    this.apiTokenRequest<ApiToken>(
      `/admin/api-tokens/${encodeURIComponent(tokenId)}/revoke`,
      'Unable to revoke the API token.',
      { method: 'POST' },
    );

  listPendingUsers = async () => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/pending-users`,
      {
        method: 'GET',
        credentials: 'include',
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ??
        'Unable to load pending users.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  listApprovedUsers = async () => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/approved-users`,
      {
        method: 'GET',
        credentials: 'include',
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to load users.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  listDeniedUsers = async () => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/denied-users`,
      {
        method: 'GET',
        credentials: 'include',
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ??
        'Unable to load denied users.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  listPendingAccessRequests = async () => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/pending-access-requests`,
      {
        method: 'GET',
        credentials: 'include',
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ??
        'Unable to load access requests.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  approveUser = async (userId: string, expectedRevision: number) => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/users/${userId}/approve`,
      {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expectedRevision }),
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to approve user.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  denyUser = async (userId: string, expectedRevision: number) => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/users/${userId}/deny`,
      {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expectedRevision }),
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to deny user.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  unblockUser = async (userId: string, expectedRevision: number) => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/users/${userId}/unblock`,
      {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expectedRevision }),
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to unblock user.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  deleteDeniedUser = async (userId: string, expectedRevision: number) => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/users/${userId}/delete`,
      {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expectedRevision }),
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ??
        'Unable to delete denied user.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  reviewAccessRequest = async (
    userId: string,
    requestType: AccessRequestType,
    decision: 'approved' | 'denied',
    expectedRevision: number,
  ) => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/users/${userId}/review-request`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ requestType, decision, expectedRevision }),
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to review request.';
      const error = new Error(message) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }

    return data;
  };

  updateUser = async (
    userId: string,
    updates: {
      isAdmin?: boolean;
      expectedRevision: number;
      roles?: NonAdminRole[];
      status?: 'approved' | 'pending' | 'denied';
    },
  ) => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/users/${userId}`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(updates),
      },
    );
    const data = await response
      .json()
      .catch(() => ({}) as Record<string, unknown>);

    if (!response.ok) {
      const message =
        (data && (data.message ?? data.error)) ?? 'Unable to update user.';
      const error = new Error(message) as Error & {
        status?: number;
        code?: string;
      };
      error.status = response.status;
      error.code = (data && (data.code ?? data.errorCode)) as
        | string
        | undefined;
      throw error;
    }

    return data;
  };

  // Cases
  casesCaseIdGetRaw = this.casesApi.casesCaseIdGetRaw.bind(this.casesApi);
  casesCaseIdGet = this.casesApi.casesCaseIdGet.bind(this.casesApi);
  casesFromHospitalCasePostRaw = this.casesApi.casesFromHospitalCasePostRaw.bind(
    this.casesApi,
  );
  casesGet = this.casesApi.casesGet.bind(this.casesApi);
  casesVerifyTokenPost = this.casesApi.casesVerifyTokenPost.bind(this.casesApi);

  // Hospital cases
  hospitalCasesHospitalCaseIdGet =
    this.hospitalCasesApi.hospitalCasesHospitalCaseIdGet.bind(
      this.hospitalCasesApi,
    );

  // Admin FHIR Mappings
  getAdminFhirMapping = async (): Promise<AdminFhirMappingResponse> => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/fhir-mapping`,
      {
        method: 'GET',
        credentials: 'include',
      },
    );
    const data = (await response
      .json()
      .catch(() => ({}))) as Partial<AdminFhirMappingResponse> & {
      message?: string;
      error?: string;
    };
    if (!response.ok) {
      const error = new Error(
        data.message ?? data.error ?? 'Unable to load FHIR mapping status.',
      ) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }
    return data as AdminFhirMappingResponse;
  };

  getAdminFhirMappingVersions = async (): Promise<AdminFhirMappingVersionsResponse> => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/fhir-mapping/versions`,
      {
        method: 'GET',
        credentials: 'include',
      },
    );
    const data = (await response
      .json()
      .catch(() => ({}))) as Partial<AdminFhirMappingVersionsResponse> & {
      message?: string;
      error?: string;
    };
    if (!response.ok) {
      const error = new Error(
        data.message ?? data.error ?? 'Unable to load FHIR mapping version history.',
      ) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }
    return {
      activeVersion: data.activeVersion ?? null,
      versions: Array.isArray(data.versions) ? data.versions : [],
    };
  };

  runFhirMappingDryRun = async (
    payload: string,
  ): Promise<FhirDryRunResponse> => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/fhir-mapping/dry-run`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ payload }),
      },
    );
    const data = (await response
      .json()
      .catch(() => ({}))) as Partial<FhirDryRunResponse> & {
      message?: string;
      error?: string;
    };
    if (!response.ok) {
      const error = new Error(
        data.message ?? data.error ?? 'Dry-run request failed.',
      ) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }
    return data as FhirDryRunResponse;
  };

  dismissFhirDiagnostic = async (
    kind: 'error' | 'warning',
    idOrIds: string | string[],
  ): Promise<void> => {
    const ids = Array.isArray(idOrIds) ? idOrIds : [idOrIds];
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/fhir-mapping/dismiss`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ kind, ids }),
      },
    );
    if (!response.ok) {
      throw new Error('Failed to dismiss diagnostic entry');
    }
  };

  clearFhirDiagnostics = async (
    kind: 'error' | 'warning' | 'all' = 'all',
  ): Promise<void> => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/fhir-mapping/clear`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ kind }),
      },
    );
    if (!response.ok) {
      throw new Error('Failed to clear diagnostics.');
    }
  };

  searchLoincCodes = async (query: string): Promise<LoincSearchResult[]> => {
    const trimmed = query.trim();
    if (trimmed.length < 2) return [];
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/fhir-mapping/loinc-search?q=${encodeURIComponent(trimmed)}`,
      {
        method: 'GET',
        credentials: 'include',
      },
    );
    const data = (await response.json().catch(() => ({}))) as {
      results?: LoincSearchResult[];
      message?: string;
    };
    if (!response.ok) {
      throw new Error(data.message ?? 'LOINC search failed.');
    }
    return Array.isArray(data.results) ? data.results : [];
  };

  // Admin Access Policy, Grants & Groups
  private adminAccessJson = async <T>(
    path: string,
    init: RequestInit = {},
    fallbackError = 'Access management request failed.',
  ): Promise<T> => {
    const response = await fetchWithAuthHandling(
      `${API_BASE_PATH}/admin/access${path}`,
      {
        credentials: 'include',
        ...init,
      },
    );
    const data = (await response.json().catch(() => ({}))) as T & {
      message?: string;
      error?: string;
    };
    if (!response.ok) {
      const error = new Error(
        data.message ?? data.error ?? fallbackError,
      ) as Error & { status?: number };
      error.status = response.status;
      throw error;
    }
    return data;
  };

  getAccessPolicy = () =>
    this.adminAccessJson<{ mode: AccessPolicyMode }>(
      '/policy',
      { method: 'GET' },
      'Unable to load access policy.',
    );

  updateAccessPolicy = (mode: AccessPolicyMode) =>
    this.adminAccessJson<{ mode: AccessPolicyMode }>(
      '/policy',
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      },
      'Unable to update access policy.',
    );

  listPatientGrants = () =>
    this.adminAccessJson<{ grants: PatientGrantItem[] }>(
      '/grants',
      { method: 'GET' },
      'Unable to load patient grants.',
    );

  createPatientGrant = (
    userId: string,
    patientId: string,
    expiresAt?: string | null,
  ) =>
    this.adminAccessJson<PatientGrantItem>(
      '/grants',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ userId, patientId, expiresAt: expiresAt ?? null }),
      },
      'Unable to create patient grant.',
    );

  revokePatientGrant = (userId: string, patientId: string) =>
    this.adminAccessJson<{ ok: boolean }>(
      `/grants/${encodeURIComponent(userId)}/${encodeURIComponent(patientId)}`,
      { method: 'DELETE' },
      'Unable to revoke patient grant.',
    );

  listAccessGroups = () =>
    this.adminAccessJson<{ groups: AccessGroupItem[] }>(
      '/groups',
      { method: 'GET' },
      'Unable to load access groups.',
    );

  createAccessGroup = (name: string, description = '') =>
    this.adminAccessJson<AccessGroupItem>(
      '/groups',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, description }),
      },
      'Unable to create access group.',
    );

  updateAccessGroup = (
    groupId: string,
    updates: { name?: string; description?: string },
  ) =>
    this.adminAccessJson<AccessGroupItem>(
      `/groups/${encodeURIComponent(groupId)}`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(updates),
      },
      'Unable to update access group.',
    );

  deleteAccessGroup = (groupId: string) =>
    this.adminAccessJson<{ ok: boolean }>(
      `/groups/${encodeURIComponent(groupId)}`,
      { method: 'DELETE' },
      'Unable to delete access group.',
    );

  addAccessGroupMember = (groupId: string, userId: string) =>
    this.adminAccessJson<{ ok: boolean }>(
      `/groups/${encodeURIComponent(groupId)}/members`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ userId }),
      },
      'Unable to add group member.',
    );

  removeAccessGroupMember = (groupId: string, userId: string) =>
    this.adminAccessJson<{ ok: boolean }>(
      `/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(userId)}`,
      { method: 'DELETE' },
      'Unable to remove group member.',
    );

  addAccessGroupPatient = (groupId: string, patientId: string) =>
    this.adminAccessJson<{ ok: boolean }>(
      `/groups/${encodeURIComponent(groupId)}/patients`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ patientId }),
      },
      'Unable to assign patient to group.',
    );

  removeAccessGroupPatient = (groupId: string, patientId: string) =>
    this.adminAccessJson<{ ok: boolean }>(
      `/groups/${encodeURIComponent(groupId)}/patients/${encodeURIComponent(patientId)}`,
      { method: 'DELETE' },
      'Unable to remove patient from group.',
    );

  // Patients
  patientsGet = this.patientsApi.patientsGet.bind(this.patientsApi);
  patientsPatientIdCasesGet = this.patientsApi.patientsPatientIdCasesGet.bind(
    this.patientsApi,
  );
  patientsPatientIdGetRaw = this.patientsApi.patientsPatientIdGetRaw.bind(
    this.patientsApi,
  );
  patientsPatientIdGet = this.patientsApi.patientsPatientIdGet.bind(
    this.patientsApi,
  );
}

export type AccessPolicyMode = 'approved_staff' | 'patient_grants';

export interface PatientGrantItem {
  user_id: string;
  user_email: string;
  user_name?: string | null;
  patient_id: string;
  patient_name: string;
  granted_by: string;
  created_at: string;
  expires_at?: string | null;
}

export interface AccessGroupMemberItem {
  user_id: string;
  email: string;
  name?: string | null;
  is_admin: boolean;
  roles: string[];
  status?: string;
  added_at: string;
}

export interface AccessGroupPatientItem {
  patient_id: string;
  name: string;
  added_at: string;
}

export interface AccessGroupItem {
  id: string;
  name: string;
  description: string;
  created_at: string;
  members: AccessGroupMemberItem[];
  patients: AccessGroupPatientItem[];
}

// Singleton instance that mirrors the prior "defaultApi" pattern.
export const defaultApi = new DefaultApi();
