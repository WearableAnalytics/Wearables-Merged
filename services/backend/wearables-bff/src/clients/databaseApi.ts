import config from '../config.js';

export interface Patient {
  id: string;
  charite_id?: string; // db_lord field
  hospital_id?: string; // optional alias used by some db_lord deployments
  name: string;
  sex?: string;
  dob?: string; // ISO date string from db_lord
  weight?: number;
  height?: number;
}

/** Payload for creating a patient. db_lord expects charite_id (UUID). */
export interface PatientBase {
  charite_id: string; // UUID string, required by db_lord
  name: string;
  sex?: string;
  dob?: string; // ISO date string
  weight?: number;
  height?: number;
}

export interface Case {
  id: string;
  status: string;
  patient_id: string;
  hospital_case_id?: string | null;
  devices?: CaseDevice[];
  wearables?: CaseWearable[];
  contexts?: string[];
}

export interface CaseDevice {
  deviceId: string;
  assignedFrom: number;
  assignedTo?: number;
}

export interface CaseWearable {
  wearableId: string;
  assignedFrom: number;
  assignedTo?: number;
}

export interface PatientQueryParams {
  lastname?: string;
  firstname?: string;
  sex?: 'female' | 'male' | 'other';
  birthRangeStart?: string;
  birthRangeEnd?: string;
  weightRangeStart?: number;
  weightRangeEnd?: number;
}

/** Researcher export API token as stored by db_lord (only its hash is stored). */
export interface ApiTokenRecord {
  id: string;
  token_hint: string;
  owner_email: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
}

export interface TelemetryPoint {
  measurement: string;
  timestamp: string;
  tags: Record<string, string>;
  fields: Record<string, unknown>;
}

/** Newest point of one vital from one source. */
export interface NewestPoint extends TelemetryPoint {
  /** Only heart-rate: the last hour as [seconds since 1970, value], oldest first. */
  lastHour?: [number, number][];
}

// What the web app needs to show a value and name its device. The rest stays here.
const NEWEST_TAGS = [
  'source-key', 'source_key', 'source-device-id', 'source-app', 'source-name', 'source-label',
  'source', 'provider', 'device-model', 'device_model', 'device',
];
const NEWEST_FIELDS = ['value', 'source_platform', 'source_name', 'source_device_id'];

function pick<T>(values: Record<string, T>, names: string[]): Record<string, T> {
  return Object.fromEntries(names.filter((name) => name in values).map((name) => [name, values[name]]));
}

// Match extraction-service TelemetryPoint.patient_id. A legacy device tag may
// still match the query after the explicit patient identity has changed.
function belongsToPatient(tags: TelemetryPoint['tags'], patientId: string): boolean {
  const ref = tags['device-id-reference'];
  const owner = tags['patient-id'] || tags.patient_id ||
    (ref?.startsWith('Patient/') ? ref.slice('Patient/'.length) : tags['device-id']);
  return owner === patientId;
}

export class DatabaseApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = 'DatabaseApiError';
  }
}

const LIST_PAGE_SIZE = 100;
const MAX_LIST_PAGES = 50;
const ACTIVE_TAG_CACHE_TTL_MS = 5 * 60_000;

class DatabaseApiClient {
  private baseUrl: string;
  private timeout: number;
  private activeTagsByPatient = new Map<
    string,
    { keys: string[]; expiresAt: number }
  >();
  private inFlightTelemetry = new Map<
    string,
    { promise: Promise<TelemetryPoint[]>; waiters: number; controller: AbortController }
  >();

  constructor() {
    this.baseUrl = config.databaseApi.baseUrl;
    this.timeout = config.databaseApi.timeout;
  }

  private async request<T>(
    endpoint: string,
    options: RequestInit = {},
  ): Promise<T> {
    const url = `${this.baseUrl}${endpoint}`;
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), this.timeout);

    try {
      const response = await fetch(url, {
        ...options,
        signal: controller.signal,
        headers: {
          'Content-Type': 'application/json',
          ...(endpoint.startsWith('/api-tokens')
            ? { 'X-Api-Token-Service-Token': config.apiTokenServiceToken }
            : { 'X-Legacy-Operator-Token': config.databaseOperatorToken }),
          ...options.headers,
        },
      });

      if (!response.ok) {
        const errorBody = await response.text();
        throw new DatabaseApiError(
          `Database API error: ${response.status} ${response.statusText} - ${errorBody}`,
          response.status,
        );
      }

      // db_lord answers deletes with 204 No Content.
      const text = await response.text();
      return (text ? JSON.parse(text) : undefined) as T;
    } catch (error) {
      if (error instanceof Error) {
        if (error.name === 'AbortError') {
          throw new Error(
            `Database API request timeout after ${this.timeout}ms`,
          );
        }
        throw error;
      }
      throw new Error('Unknown error occurred');
    } finally {
      clearTimeout(timeoutId);
    }
  }

  // Patient Operations
  async createPatient(patient: PatientBase): Promise<Patient> {
    return this.request<Patient>('/patients/', {
      method: 'POST',
      body: JSON.stringify(patient),
    });
  }

  async getPatients(params?: PatientQueryParams): Promise<Patient[]> {
    // db_lord filters: name__ilike, sex, dob__ge / dob__le. Weight is not a
    // server-side filter, so it is applied here.
    const queryParams = new URLSearchParams();
    const name = [params?.firstname, params?.lastname]
      .filter(Boolean)
      .join(' ');
    if (name) queryParams.set('name__ilike', `%${name}%`);
    if (params?.sex) queryParams.set('sex', params.sex);
    if (params?.birthRangeStart)
      queryParams.set('dob__ge', params.birthRangeStart);
    if (params?.birthRangeEnd) queryParams.set('dob__le', params.birthRangeEnd);

    const patients = await this.listAll<Patient>('/patients/', queryParams);
    return patients.filter(
      (patient) =>
        (params?.weightRangeStart === undefined ||
          (patient.weight !== undefined &&
            patient.weight >= params.weightRangeStart)) &&
        (params?.weightRangeEnd === undefined ||
          (patient.weight !== undefined &&
            patient.weight <= params.weightRangeEnd)),
    );
  }

  /** The patient with this charite_id (unique in db_lord), or undefined. */
  async findPatientByChariteId(chariteId: string): Promise<Patient | undefined> {
    const patients = await this.listAll<Patient>(
      '/patients/',
      new URLSearchParams({ charite_id: chariteId }),
    );
    // Compare again: a server that ignores the filter would return every patient.
    return patients.find((patient) => patient.charite_id?.toLowerCase() === chariteId);
  }

  async getPatient(patientId: string): Promise<Patient> {
    return this.request<Patient>(`/patients/${patientId}`);
  }

  /** The access rules of the patient dashboards. */
  async mayView(patientId: string, userId: string): Promise<boolean> {
    const { allowed } = await this.request<{ allowed: unknown }>(
      `/patients/${encodeURIComponent(patientId)}/viewers/${encodeURIComponent(userId)}`,
    );
    return allowed === true;
  }

  // charite_id is immutable in db_lord; send only the fields that change.
  async updatePatient(
    patientId: string,
    patient: Partial<Omit<PatientBase, 'charite_id'>>,
  ): Promise<void> {
    await this.request<void>(`/patients/${patientId}`, {
      method: 'PATCH',
      body: JSON.stringify(patient),
    });
  }

  async deletePatient(patientId: string): Promise<void> {
    await this.request<void>(`/patients/${patientId}`, {
      method: 'DELETE',
    });
  }

  async getPatientCases(patientId: string, status?: string): Promise<Case[]> {
    const query = status ? `?status=${status}` : '';
    return this.request<Case[]>(`/patients/${patientId}/cases${query}`);
  }

  // Case Operations
  // db_lord rejects unknown fields; devices, wearables and contexts are linked
  // through the /cases/{id}/devices|wearables|contexts/{itemId} endpoints.
  /** Returns the patient's active case unchanged or creates one, in one database transaction. */
  async getOrCreateActiveCase(
    patientId: string,
    hospitalCaseId: string,
  ): Promise<{ created: boolean; case: Case }> {
    return this.request(`/patients/${patientId}/active-case`, {
      method: 'POST',
      body: JSON.stringify({ hospital_case_id: hospitalCaseId }),
    });
  }

  async getCase(caseId: string): Promise<Case> {
    return this.request<Case>(`/cases/${caseId}`);
  }

  async updateCase(
    caseId: string,
    caseData: { status?: string; patient_id?: string },
  ): Promise<void> {
    await this.request<void>(`/cases/${caseId}`, {
      method: 'PATCH',
      body: JSON.stringify(caseData),
    });
  }

  async deleteCase(caseId: string): Promise<void> {
    await this.request<void>(`/cases/${caseId}`, {
      method: 'DELETE',
    });
  }

  async getCases(): Promise<Case[]> {
    return this.listAll<Case>('/cases/');
  }

  /** Newest vitals of up to 64 patients. db_lord answers 404 while this is switched off. */
  async getNewestPoints(
    patientIds: string[],
  ): Promise<{ generatedAt: string; itemsByPatient: Map<string, NewestPoint[]> }> {
    const body = await this.request<{
      generated_at: string;
      patients: { patient_id: string; items: (TelemetryPoint & { last_hour?: [number, number][] })[] }[];
    }>('/telemetry/newest', {
      method: 'POST',
      body: JSON.stringify({ patient_ids: patientIds }),
    });
    return {
      generatedAt: body.generated_at,
      itemsByPatient: new Map(
        body.patients.map(({ patient_id, items }) => [
          patient_id,
          items.map(({ measurement, timestamp, tags, fields, last_hour }) => ({
            measurement,
            timestamp,
            tags: pick(tags, NEWEST_TAGS),
            fields: pick(fields, NEWEST_FIELDS),
            ...(last_hour ? { lastHour: last_hour } : {}),
          })),
        ]),
      ),
    };
  }

  // Researcher export API tokens
  async createApiToken(token: {
    token_hash: string;
    token_hint: string;
    owner_email: string;
    name: string;
  }): Promise<ApiTokenRecord> {
    return this.request<ApiTokenRecord>('/api-tokens/', {
      method: 'POST',
      body: JSON.stringify(token),
    });
  }

  async listApiTokens(
    params: { ownerEmail?: string; includeRevoked?: boolean } = {},
  ): Promise<ApiTokenRecord[]> {
    const query = new URLSearchParams();
    if (params.ownerEmail) query.set('owner_email', params.ownerEmail);
    if (params.includeRevoked) query.set('include_revoked', 'true');
    return this.request<ApiTokenRecord[]>(`/api-tokens/?${query}`);
  }

  /** The active token with this hash, or undefined if it is unknown or revoked. */
  async verifyApiToken(tokenHash: string): Promise<ApiTokenRecord | undefined> {
    try {
      return await this.request<ApiTokenRecord>('/api-tokens/verify', {
        method: 'POST',
        body: JSON.stringify({ token_hash: tokenHash }),
      });
    } catch (error) {
      if (error instanceof DatabaseApiError && error.status === 404)
        return undefined;
      throw error;
    }
  }

  async revokeApiToken(
    tokenId: string,
    revokedBy: string,
  ): Promise<ApiTokenRecord> {
    return this.request<ApiTokenRecord>(
      `/api-tokens/${encodeURIComponent(tokenId)}/revoke`,
      {
        method: 'POST',
        body: JSON.stringify({ revoked_by: revokedBy }),
      },
    );
  }

  private async queryLatestEndpoint(
    tagKey: string,
    tagValue: string,
    end: string,
    signal: AbortSignal,
  ): Promise<{ supported: boolean; timestamp: string | null }> {
    const params = new URLSearchParams({
      start: '1970-01-01T00:00:00.000Z',
      end,
      [tagKey]: tagValue,
    });
    const response = await fetch(`${this.baseUrl}/telemetry/latest?${params}`, {
      signal,
      headers: {
        Accept: 'application/json',
        'X-Legacy-Operator-Token': config.databaseOperatorToken,
      },
    });
    if (response.status === 404) {
      return { supported: false, timestamp: null };
    }
    if (!response.ok) {
      throw new DatabaseApiError('Telemetry lookup failed', response.status);
    }
    const body = (await response.json()) as Record<string, unknown>;
    if (!body || !('latest_timestamp' in body)) {
      return { supported: false, timestamp: null };
    }
    const rawTs = body.latest_timestamp;
    if (rawTs === null || rawTs === undefined) {
      return { supported: true, timestamp: null };
    }
    if (typeof rawTs !== 'string' || !Number.isFinite(Date.parse(rawTs))) {
      throw new DatabaseApiError('Invalid telemetry time', 502);
    }
    return { supported: true, timestamp: rawTs };
  }

  private async queryLatestPaginated(
    patientId: string,
    tagKey: string,
    tagValue: string,
    end: string,
    signal: AbortSignal,
  ): Promise<string | null> {
    const params = new URLSearchParams({
      start: '1970-01-01T00:00:00.000Z',
      end,
      limit: '1',
      [tagKey]: tagValue,
    });
    // A legacy device match may belong to a different patient. Continue
    // to older pages in that case, within the same request deadline.
    for (let page = 0; page < MAX_LIST_PAGES; page++) {
      const response = await fetch(`${this.baseUrl}/telemetry/?${params}`, {
        signal,
        headers: {
          Accept: 'application/json',
          'X-Legacy-Operator-Token': config.databaseOperatorToken,
        },
      });
      if (!response.ok) throw new DatabaseApiError('Telemetry lookup failed', response.status);
      const body = (await response.json()) as {
        items: TelemetryPoint[]; has_more?: boolean; next_end?: string;
      };
      const match = body.items.find(p => belongsToPatient(p.tags, patientId));
      if (match) {
        if (!Number.isFinite(Date.parse(match.timestamp))) {
          throw new DatabaseApiError('Invalid telemetry time', 502);
        }
        return match.timestamp;
      }
      if (!body.has_more) return null;
      if (!body.next_end || body.next_end === params.get('end')) {
        throw new DatabaseApiError('Invalid telemetry cursor', 502);
      }
      params.set('end', body.next_end);
      params.set('limit', String(LIST_PAGE_SIZE));
    }
    throw new DatabaseApiError('Latest telemetry lookup incomplete', 502);
  }

  /**
   * Finds the most recent telemetry timestamp for a patient across all known tag keys
   * Uses db_lords /telemetry/latest endpoint (index/aggregate) (with fallback)
   */
  async getLatestTelemetryTimestamp(patientId: string): Promise<string | null> {
    const tagFilters: Array<[string, string]> = [
      ['patient-id', patientId],
      ['patient_id', patientId],
      ['device-id', patientId],
      ['device-id-reference', `Patient/${patientId}`],
    ];

    const end = new Date(Date.now()).toISOString();
    const timestamps = await Promise.all(
      tagFilters.map(async ([tagKey, tagValue]) => {
        const controller = new AbortController();
        const timeoutId = setTimeout(
          () => controller.abort(),
          Math.max(this.timeout, 30_000),
        );
        try {
          const fast = await this.queryLatestEndpoint(
            tagKey,
            tagValue,
            end,
            controller.signal,
          );
          if (fast.supported) {
            if (!fast.timestamp) return null;
            if (tagKey !== 'device-id') return fast.timestamp;
            // For legacy device-id
            const verifiedEnd = new Date(Date.parse(fast.timestamp) + 1).toISOString();
            return await this.queryLatestPaginated(
              patientId,
              tagKey,
              tagValue,
              verifiedEnd,
              controller.signal,
            );
          }
          return await this.queryLatestPaginated(
            patientId,
            tagKey,
            tagValue,
            end,
            controller.signal,
          );
        } finally {
          clearTimeout(timeoutId);
        }
      }),
    );

    let latest: string | null = null;
    let latestMs = -Infinity;
    for (const ts of timestamps) {
      if (!ts) continue;
      const ms = new Date(ts).getTime();
      if (ms > latestMs) {
        latestMs = ms;
        latest = ts;
      }
    }
    return latest;
  }

  /**
   * Streams telemetry for one patient directly from db_lord (/telemetry/stream) and deduplicates.
   * Supports AbortSignal forwarding, patient active tag key caching and in-flight deduplication
   */
  async getPatientTelemetry(
    patientId: string,
    startIso: string,
    endIso: string,
    signal?: AbortSignal,
    maxPoints?: number | null,
  ): Promise<TelemetryPoint[]> {
    const flightKey = `${patientId}|${startIso}|${endIso}|${maxPoints ?? ''}`;
    let flight = this.inFlightTelemetry.get(flightKey);

    if (!flight) {
      const controller = new AbortController();
      const promise = this.fetchPatientTelemetryUncached(
        patientId,
        startIso,
        endIso,
        controller.signal,
        maxPoints,
      ).finally(() => {
        if (this.inFlightTelemetry.get(flightKey)?.controller === controller) {
          this.inFlightTelemetry.delete(flightKey);
        }
      });
      flight = { promise, waiters: 0, controller };
      this.inFlightTelemetry.set(flightKey, flight);
    }

    flight.waiters += 1;
    const currentFlight = flight;

    const onClientAbort = () => {
      currentFlight.waiters -= 1;
      if (currentFlight.waiters <= 0) {
        currentFlight.controller.abort();
      }
    };

    if (signal?.aborted) {
      onClientAbort();
      throw new Error('Request aborted');
    }

    signal?.addEventListener('abort', onClientAbort, { once: true });
    try {
      return await currentFlight.promise;
    } finally {
      signal?.removeEventListener('abort', onClientAbort);
    }
  }

  private async fetchPatientTelemetryUncached(
    patientId: string,
    startIso: string,
    endIso: string,
    signal: AbortSignal,
    maxPoints?: number | null,
  ): Promise<TelemetryPoint[]> {
    const allTagFilters: Array<[string, string]> = [
      ['patient-id', patientId],
      ['patient_id', patientId],
      ['device-id', patientId],
      ['device-id-reference', `Patient/${patientId}`],
    ];

    const cachedTags = this.activeTagsByPatient.get(patientId);
    const now = Date.now();
    const tagFilters =
      cachedTags && cachedTags.expiresAt > now && cachedTags.keys.length > 0
        ? allTagFilters.filter(([k]) => cachedTags.keys.includes(k))
        : allTagFilters;

    const results = await Promise.all(
      tagFilters.map(async ([tagKey, tagValue]) => {
        const params = new URLSearchParams({
          start: startIso,
          end: endIso,
          [tagKey]: tagValue,
        });
        if (typeof maxPoints === 'number' && maxPoints > 0) {
          params.set('max_points', String(Math.round(maxPoints)));
        }
        const url = `${this.baseUrl}/telemetry/stream?${params.toString()}`;
        const controller = new AbortController();
        const onUpstreamAbort = () => controller.abort();
        signal.addEventListener('abort', onUpstreamAbort, { once: true });
        const timeoutId = setTimeout(
          () => controller.abort(),
          Math.max(this.timeout, 30_000),
        );

        try {
          const response = await fetch(url, {
            signal: controller.signal,
            headers: {
              Accept: 'application/x-ndjson, application/json',
              'X-Legacy-Operator-Token': config.databaseOperatorToken,
            },
          });
          if (!response.ok) {
            throw new DatabaseApiError('Telemetry request failed', response.status);
          }

          const text = await response.text();
          const points: TelemetryPoint[] = [];
          for (const line of text.split('\n')) {
            const trimmed = line.trim();
            if (!trimmed) continue;
            // A partial response would look like a valid but smaller daily total.
            let parsed: TelemetryPoint;
            try {
              parsed = JSON.parse(trimmed) as TelemetryPoint;
            } catch {
              throw new DatabaseApiError('Unreadable telemetry row', 502);
            }
            if (!parsed?.measurement || !Number.isFinite(Date.parse(parsed.timestamp)) ||
              !parsed.tags || !parsed.fields) {
              throw new DatabaseApiError('Incomplete telemetry row', 502);
            }
            if (belongsToPatient(parsed.tags, patientId)) points.push(parsed);
          }
          return { tagKey, points };
        } finally {
          clearTimeout(timeoutId);
          signal.removeEventListener('abort', onUpstreamAbort);
        }
      }),
    );

    // Remember which tag keys actually hold data for this patient
    if (tagFilters.length === allTagFilters.length) {
      const nonEmptyKeys = results
        .filter((r) => r.points.length > 0)
        .map((r) => r.tagKey);
      if (nonEmptyKeys.length > 0) {
        this.activeTagsByPatient.set(patientId, {
          keys: nonEmptyKeys,
          expiresAt: Date.now() + ACTIVE_TAG_CACHE_TTL_MS,
        });
      }
    }

    const seen = new Set<string>();
    const merged: TelemetryPoint[] = [];
    for (const { points: batch } of results) {
      for (const pt of batch) {
        const cleanFields: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(pt.fields)) {
          if (k !== 't_ingested') cleanFields[k] = v;
        }
        const cleanTags: Record<string, string> = {};
        for (const [k, v] of Object.entries(pt.tags)) {
          if (k !== 'host') cleanTags[k] = v;
        }
        // Collapse copies returned by multiple tag queries without hiding a
        // unit change, distinct writer or conflicting native record.
        const dedupeKey = JSON.stringify([
          pt.measurement, pt.timestamp, cleanTags['source-key'] ?? cleanTags.source_key,
          cleanTags.provider, cleanTags.source, cleanTags['source-device-id'],
          cleanTags.valueUnit ?? cleanTags.unit,
          Object.entries(cleanFields).sort(([a], [b]) => a.localeCompare(b)),
        ]);
        if (seen.has(dedupeKey)) continue;
        seen.add(dedupeKey);
        merged.push({
          measurement: pt.measurement,
          timestamp: pt.timestamp,
          tags: cleanTags,
          fields: cleanFields,
        });
      }
    }

    merged.sort(
      (a, b) =>
        new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime(),
    );
    return merged;
  }

  /**
   * Reads every page of a db_lord list endpoint ({ items, next_page }).
   * Older db_lord images answered with a plain array; that still works.
   */
  private async listAll<T>(
    endpoint: string,
    params = new URLSearchParams(),
  ): Promise<T[]> {
    const items: T[] = [];
    let cursor: string | null = null;
    for (let page = 0; page < MAX_LIST_PAGES; page++) {
      const query = new URLSearchParams(params);
      query.set('size', String(LIST_PAGE_SIZE));
      if (cursor) query.set('cursor', cursor);

      const body = await this.request<
        T[] | { items: T[]; next_page: string | null }
      >(`${endpoint}?${query}`);
      if (Array.isArray(body)) return body;

      items.push(...body.items);
      cursor = body.next_page;
      if (!cursor) break;
    }
    return items;
  }
}

export const databaseApiClient = new DatabaseApiClient();
