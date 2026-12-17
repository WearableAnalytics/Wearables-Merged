import metrics from '../metrics.json';
import type { Verdict } from '../types';

/** The daily metrics a rule can watch; equal to the llm-worker catalog (a test there checks the JSON). */
export const METRICS: { metric: string; label: string; unit: string }[] = metrics;

export function metricLabel(metric: string): string {
  return METRICS.find((m) => m.metric === metric)?.label ?? metric;
}

export function metricUnit(metric: string): string {
  return METRICS.find((m) => m.metric === metric)?.unit ?? '';
}

export const VERDICT_ORDER: Verdict[] = ['deviates', 'no_data', 'not_evaluable', 'as_expected'];

export const VERDICTS: Record<Verdict, { label: string; hint: string }> = {
  deviates: { label: 'Deviates', hint: "Differs from the patient's own baseline, or meets the rule" },
  no_data: { label: 'Missing', hint: 'The device offers it, but the value is missing or too sparse' },
  not_evaluable: { label: 'Not measured', hint: "None of the patient's devices measures this" },
  as_expected: { label: 'As expected', hint: 'Every value needed was there; none deviates' },
};
