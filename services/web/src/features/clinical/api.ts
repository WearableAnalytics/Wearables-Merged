// The chat and scheduler APIs of the llm-worker, reached through the BFF under /clinical/{chat,scheduler}. The BFF
// checks the session and fills in who asked, so no request here carries a user name.
import { API_BASE_PATH } from '@/api/defaultApi';
import { dispatchSessionExpiredEvent } from '@/lib/authSession';
import type {
  ChatCreated, Cohort, ExplainTask, Notification, Patient, Report, Rule, RuleDetail, RuleEvent, RuleSpec,
  RuleStatusChange, TaskSummary,
} from './types';

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

type Body = Record<string, unknown>;

function describe(status: number, data: unknown): string {
  const d = (data ?? {}) as { detail?: unknown; error?: unknown; message?: unknown };
  if (typeof d.detail === 'string') return d.detail;
  if (Array.isArray(d.detail)) {
    return d.detail
      .map((e: { loc?: unknown[]; msg?: string }) => `${(e.loc ?? []).slice(1).join('.') || 'request'}: ${e.msg}`)
      .join('; ');
  }
  if (typeof d.error === 'string') return d.error;
  if (typeof d.message === 'string') return d.message;
  return `The server answered ${status}.`;
}

async function request<T>(service: 'chat' | 'scheduler', path: string, method = 'GET', body?: Body): Promise<T> {
  const response = await fetch(`${API_BASE_PATH}/clinical/${service}${path}`, {
    method,
    credentials: 'include',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data: unknown = await response.json().catch(() => null);
  if (response.status === 401) dispatchSessionExpiredEvent();
  if (!response.ok) throw new ApiError(response.status, describe(response.status, data));
  return data as T;
}

export const chatApi = {
  patients: () => request<Patient[]>('chat', '/patients'),
  ask: (q: { text: string; patient_id: string; start: string; end: string }) =>
    request<ChatCreated>('chat', '/chat', 'POST', q),
  tasks: (limit = 20) =>
    request<TaskSummary[]>('chat', `/tasks?trigger=chat&template=patient_explain&limit=${limit}`),
  task: (taskId: number) => request<ExplainTask>('chat', `/tasks/${taskId}`),
};

export type RuleAction = 'activate' | 'pause' | 'archive';

export const schedulerApi = {
  patients: () => request<Patient[]>('scheduler', '/patients'),
  cohorts: () => request<Cohort[]>('scheduler', '/cohorts'),
  createCohort: (c: { name: string; patient_ids: string[] }) => request<Cohort>('scheduler', '/cohorts', 'POST', c),
  rules: () => request<Rule[]>('scheduler', '/rules'),
  rule: (ruleId: number) => request<RuleDetail>('scheduler', `/rules/${ruleId}`),
  createRule: (spec: RuleSpec) =>
    request<{ rule_id: number; status: string }>('scheduler', '/rules', 'POST', { spec }),
  saveRule: (ruleId: number, spec: RuleSpec) =>
    request<{ rule_id: number; version: number }>('scheduler', `/rules/${ruleId}`, 'PUT', { spec }),
  act: (ruleId: number, action: RuleAction) =>
    request<RuleStatusChange>('scheduler', `/rules/${ruleId}/${action}`, 'POST', {}),
  mute: (ruleId: number, until: string) =>
    request<{ rule_id: number; muted_until: string }>('scheduler', `/rules/${ruleId}/mute`, 'POST', { until }),
  runNow: (ruleId: number) => request<{ task_id: number }>('scheduler', `/rules/${ruleId}/run-now`, 'POST', {}),
  events: (ruleId: number) => request<RuleEvent[]>('scheduler', `/rules/${ruleId}/events`),
  reports: (ruleId: number, limit = 20) => request<Report[]>('scheduler', `/rules/${ruleId}/reports?limit=${limit}`),
  notifications: (limit = 20) => request<Notification[]>('scheduler', `/notifications?limit=${limit}`),
};
