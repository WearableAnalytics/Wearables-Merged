// The platform's plugins, reached through the BFF under /plugins. The BFF decides what the user sees and may do.
import { API_BASE_PATH } from '@/api/defaultApi';
import { dispatchSessionExpiredEvent } from '@/lib/authSession';

export type AnalysisView = {
  /** uid of the Grafana dashboard */
  id: string;
  title: string;
  description: string;
  /** time range shown at first */
  days?: number;
  icon?: string;
  /** there is a second dashboard `<id>-same-scale` with fixed axes, for comparing */
  sameScale?: boolean;
  /** a page of the plugin itself instead of a Grafana dashboard */
  page?: boolean;
  /** explains something and shows no results: no time range, no updates, last in the menu */
  static?: boolean;
};

export type Plugin = {
  name: string;
  title: string;
  /** on the round button; at most 14 characters */
  shortTitle: string;
  icon?: string;
  /** a version tag or a full commit */
  version: string | null;
  /** false: the plugin has neither settings nor an export */
  hasApi: boolean;
  dashboards: AnalysisView[];
  canConfigure: boolean;
  canExport: boolean;
};

export type SettingValue = string | number | boolean;

export type SettingSchema = {
  title?: string;
  description?: string;
  type: 'number' | 'integer' | 'string' | 'boolean';
  default?: SettingValue;
  minimum?: number;
  maximum?: number;
  enum?: string[];
  'x-advanced'?: boolean;
  'x-unit'?: string;
};

export type AnalysisSchema = {
  id: string;
  title: string;
  description?: string;
  schema: { properties: Record<string, SettingSchema> };
};

export type AnalysisSettings = {
  id: string;
  changedBy: string | null;
  changedAt: string | null;
  values: Record<string, SettingValue>;
};

export type SettingChange = {
  changedAt: string;
  analysis: string;
  setting: string;
  old: string;
  new: string;
  changedBy: string;
};

const BASE = `${API_BASE_PATH}/plugins`;

async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    method,
    credentials: 'include',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 401) dispatchSessionExpiredEvent();
  const data = (await response.json().catch(() => null)) as (T & { error?: unknown }) | null;
  if (!response.ok) {
    throw new Error(typeof data?.error === 'string' ? data.error : `The server answered ${response.status}.`);
  }
  return data as T;
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** What an export contains; without a patient or analysis, all of them. */
export type ExportFilter = { from?: Date; to?: Date; patient?: string; analysis?: string };

function filterQuery({ from, to, patient, analysis }: ExportFilter): string {
  const params = new URLSearchParams();
  if (from) params.set('from', from.toISOString());
  if (to) params.set('to', to.toISOString());
  if (patient) params.set('patient', patient);
  if (analysis) params.set('analysis', analysis);
  const query = params.toString();
  return query ? `?${query}` : '';
}

export const pluginsApi = {
  /** Explanations come last in every menu, wherever the plugin lists them. */
  list: async () =>
    (await request<{ plugins: Plugin[] }>('')).plugins.map((plugin) => ({
      ...plugin,
      dashboards: [...plugin.dashboards].sort((a, b) => Number(a.static ?? false) - Number(b.static ?? false)),
    })),
  schema: async (name: string) => (await request<{ analyses: AnalysisSchema[] }>(`/${name}/config/schema`)).analyses,
  settings: async (name: string) => (await request<{ analyses: AnalysisSettings[] }>(`/${name}/config`)).analyses,
  changes: async (name: string) => (await request<{ data: SettingChange[] }>(`/${name}/config/changes`)).data,
  save: async (name: string, analysis: string, values: Record<string, SettingValue>) =>
    (await request<{ analyses: AnalysisSettings[] }>(`/${name}/config/${analysis}`, 'PUT', values)).analyses,
  reset: async (name: string, analysis: string) =>
    (await request<{ analyses: AnalysisSettings[] }>(`/${name}/config/${analysis}`, 'DELETE')).analyses,
  csvUrl: (name: string, filter: ExportFilter) => `${BASE}/${name}/export/results.csv${filterQuery(filter)}`,

  /** What a page of the plugin shows for this patient; the page itself gets it unchanged. */
  pageData: (name: string, id: string, caseToken: string) => request<object>(`/${name}/page/${id}/data`, 'POST', { caseToken }),

  /** Prepares a FHIR bulk export. Returns the address of the file, or null if there are no results. */
  prepareFhir: async (name: string, filter: ExportFilter, signal: AbortSignal): Promise<string | null> => {
    const { id } = await request<{ id: string }>(`/${name}/fhir/$export${filterQuery(filter)}`);
    const path = `/${name}/fhir/export/${encodeURIComponent(id)}`;
    while (!signal.aborted) {
      const response = await fetch(`${BASE}${path}`, { credentials: 'include', signal });
      if (response.status === 200) {
        const { output } = (await response.json()) as { output: { type: string }[] };
        return output.length > 0 ? `${BASE}${path}/${output[0].type}.ndjson` : null;
      }
      if (response.status !== 202) throw new Error('The export could not be prepared. Try again.');
      await wait(2000);
    }
    throw new DOMException('Aborted', 'AbortError');
  },
};
