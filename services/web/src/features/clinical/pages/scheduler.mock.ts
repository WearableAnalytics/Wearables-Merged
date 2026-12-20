// Shared by the scheduler page tests: the scheduler API answering from the llm-worker fixtures.
import { vi } from 'vitest';
import patients from '@fixtures/scheduler/patients.json';
import cohorts from '@fixtures/scheduler/cohorts.json';
import rules from '@fixtures/scheduler/rules.json';
import rule from '@fixtures/scheduler/rule.json';
import reports from '@fixtures/scheduler/reports.json';
import notifications from '@fixtures/scheduler/notifications.json';
import events from '@fixtures/scheduler/rule_events.json';
import status from '@fixtures/scheduler/rule_status.json';
import type { Cohort, Notification, Patient, Report, Rule, RuleDetail, RuleEvent, RuleStatusChange } from '../types';
import type { schedulerApi } from '../api';

export function mockScheduler(api: { [K in keyof typeof schedulerApi]: ReturnType<typeof vi.fn> }) {
  api.patients.mockResolvedValue(patients as Patient[]);
  api.cohorts.mockResolvedValue(structuredClone(cohorts) as Cohort[]);
  api.rules.mockResolvedValue(structuredClone(rules) as Rule[]);
  api.rule.mockResolvedValue(structuredClone(rule) as RuleDetail);
  api.reports.mockImplementation(async (_id: number, limit = 20) => (reports as Report[]).slice(0, limit));
  api.notifications.mockResolvedValue(notifications as Notification[]);
  api.act.mockResolvedValue(status as RuleStatusChange);
  api.events.mockResolvedValue(events as RuleEvent[]);
  api.mute.mockResolvedValue({});
  api.runNow.mockResolvedValue({ task_id: 400 });
  api.createRule.mockResolvedValue({ rule_id: 3, status: 'draft' });
  api.saveRule.mockResolvedValue({ rule_id: 1, version: 2 });
  api.createCohort.mockImplementation(async (c: { name: string; patient_ids: string[] }) => ({ cohort_id: 9, owner: 'me', ...c }));
}

export const schedulerMockFactory = async (importOriginal: () => Promise<typeof import('../api')>) => {
  const real = await importOriginal();
  const names = Object.keys(real.schedulerApi) as (keyof typeof real.schedulerApi)[];
  return { ...real, schedulerApi: Object.fromEntries(names.map((n) => [n, vi.fn()])) };
};
