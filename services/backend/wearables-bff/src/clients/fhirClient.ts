/** The parts of FHIR R4 that the hospital case lookup reads. */
export interface FhirIdentifier {
  use?: string;
  system?: string;
  value?: string;
}

export interface FhirEncounter {
  resourceType: 'Encounter';
  id?: string;
  status?: string;
  identifier?: FhirIdentifier[];
  type?: { coding?: { system?: string; code?: string }[] }[];
  subject?: { reference?: string };
}

export interface FhirPatient {
  resourceType: 'Patient';
  id?: string;
  identifier?: FhirIdentifier[];
  name?: { use?: string; text?: string; family?: string; given?: string[] }[];
  gender?: string;
  birthDate?: string;
}

type FhirResource = FhirEncounter | FhirPatient | { resourceType: string };

interface FhirBundle {
  resourceType: 'Bundle';
  entry?: { resource?: FhirResource }[];
  link?: { relation?: string; url?: string }[];
}

export type FhirErrorCode =
  | 'FHIR_TIMEOUT'
  | 'FHIR_UNAVAILABLE'
  | 'FHIR_BAD_RESPONSE'
  | 'HOSPITAL_CASE_AMBIGUOUS'
  | 'HOSPITAL_CASE_INCOMPLETE';

/**
 * Safe to log: messages are fixed texts. Never put case numbers, names, URLs or
 * response bodies into them, and do not attach the original error as a cause.
 */
export class FhirError extends Error {
  readonly status: 502 | 504;

  constructor(
    readonly code: FhirErrorCode,
    message: string,
  ) {
    super(message);
    this.name = 'FhirError';
    this.status = code === 'FHIR_TIMEOUT' ? 504 : 502;
  }
}

export interface FhirClientOptions {
  baseUrl: string;
  timeoutMs: number;
  credentials?: { username: string; password: string };
}

const MAX_PAGES = 5;

/** FHIR gives these characters a meaning in search values, e.g. a comma means OR. */
const escapeSearchValue = (value: string) => value.replace(/[\\$,|]/g, '\\$&');

/** Some servers answer 400 instead of 404 when a resource does not exist. */
const isNotFoundOutcome = (body: unknown): boolean => {
  const outcome = body as { resourceType?: string; issue?: unknown } | null | undefined;
  return (
    outcome?.resourceType === 'OperationOutcome' &&
    Array.isArray(outcome.issue) &&
    outcome.issue.some((issue) => issue?.code === 'not-found')
  );
};

export class FhirClient {
  private readonly baseUrl: string;
  private readonly headers: Record<string, string>;

  constructor(private readonly options: FhirClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '');
    this.headers = { Accept: 'application/fhir+json' };
    if (options.credentials) {
      const { username, password } = options.credentials;
      this.headers.Authorization = `Basic ${Buffer.from(`${username}:${password}`, 'utf8').toString('base64')}`;
    }
  }

  /** One time limit for all requests of a lookup. */
  startDeadline(): AbortSignal {
    return AbortSignal.timeout(this.options.timeoutMs);
  }

  /** Encounters with this identifier, together with the patients the server includes. */
  async searchEncountersByIdentifier(system: string, value: string, signal = this.startDeadline()) {
    const query = new URLSearchParams({
      identifier: `${escapeSearchValue(system)}|${escapeSearchValue(value)}`,
      _include: 'Encounter:patient',
    });
    const resources = await this.search(`${this.baseUrl}/Encounter?${query}`, signal);
    return {
      encounters: resources.filter((r): r is FhirEncounter => r.resourceType === 'Encounter'),
      patients: resources.filter((r): r is FhirPatient => r.resourceType === 'Patient'),
    };
  }

  /** The patient with this resource id, or undefined if the server does not have it. */
  async readPatient(id: string, signal = this.startDeadline()): Promise<FhirPatient | undefined> {
    const { status, body } = await this.getJson(
      `${this.baseUrl}/Patient/${encodeURIComponent(id)}`,
      signal,
    );
    if (status === 404 || status === 410 || (status === 400 && isNotFoundOutcome(body)))
      return undefined;
    this.requireOk(status);
    const patient = body as Partial<FhirPatient> | null | undefined;
    if (patient?.resourceType !== 'Patient' || patient.id !== id)
      throw new FhirError('FHIR_BAD_RESPONSE', 'The FHIR server did not return the requested patient');
    return patient as FhirPatient;
  }

  /** Reads all pages. Bundle.total is optional and some servers send null, so it is not used. */
  private async search(firstUrl: string, signal: AbortSignal): Promise<FhirResource[]> {
    const resources: FhirResource[] = [];
    let url = firstUrl;
    for (let page = 0; page < MAX_PAGES; page++) {
      const bundle = await this.getBundle(url, signal);
      for (const entry of bundle.entry ?? []) {
        if (entry?.resource?.resourceType) resources.push(entry.resource);
      }
      const next = bundle.link?.find((link) => link?.relation === 'next')?.url;
      if (!next) return resources;
      url = this.resolveNextPage(next, url);
    }
    // A partial result could hide a match that points to another patient.
    throw new FhirError('FHIR_BAD_RESPONSE', 'The FHIR server returned too many result pages');
  }

  /** The login is sent with every page, so a page on another server is refused. */
  private resolveNextPage(next: string, current: string): string {
    let resolved: URL | undefined;
    try {
      resolved = new URL(next, current);
    } catch {
      // Reported below.
    }
    if (resolved?.origin !== new URL(this.baseUrl).origin)
      throw new FhirError('FHIR_BAD_RESPONSE', 'The FHIR server returned an unusable next page link');
    return resolved.href;
  }

  private requireOk(status: number) {
    if (status !== 200)
      throw new FhirError('FHIR_BAD_RESPONSE', `The FHIR server answered with status ${status}`);
  }

  /** The body is undefined if it is not JSON. */
  private async getJson(url: string, signal: AbortSignal): Promise<{ status: number; body: unknown }> {
    let status: number;
    let text: string;
    try {
      // A redirect usually means a login page. Following it could also pass the login on.
      const response = await fetch(url, { headers: this.headers, signal, redirect: 'error' });
      status = response.status;
      text = await response.text();
    } catch {
      if (signal.aborted) throw new FhirError('FHIR_TIMEOUT', 'The FHIR server did not answer in time');
      throw new FhirError('FHIR_UNAVAILABLE', 'The FHIR server could not be reached');
    }
    try {
      return { status, body: JSON.parse(text) };
    } catch {
      // The parser's message quotes the response, so it is dropped here.
      return { status, body: undefined };
    }
  }

  private async getBundle(url: string, signal: AbortSignal): Promise<FhirBundle> {
    const response = await this.getJson(url, signal);
    this.requireOk(response.status);
    const body = response.body as Partial<FhirBundle> | null | undefined;
    if (
      body?.resourceType !== 'Bundle' ||
      (body.entry != null && !Array.isArray(body.entry)) ||
      (body.link != null && !Array.isArray(body.link))
    )
      throw new FhirError('FHIR_BAD_RESPONSE', 'The FHIR server did not return a search result');
    return body as FhirBundle;
  }
}
