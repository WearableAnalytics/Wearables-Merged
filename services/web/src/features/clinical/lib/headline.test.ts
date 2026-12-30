import { describe, expect, test } from 'vitest';
import flu from '@fixtures/web/task_explain_progressive_flu.json';
import missing from '@fixtures/web/task_explain_missing_coverage.json';
import stable from '@fixtures/web/task_explain_stable_control.json';
import type { ExplainOutput } from '../types';
import { explainHeadline } from './headline';

const out = (task: { output: unknown }) => task.output as ExplainOutput;

describe('the one-line conclusion is built from the values, not by the model', () => {
  test('names when the deviation started and which measurements deviate', () => {
    const headline = explainHeadline(out(flu));
    expect(headline.tone).toBe('deviates');
    expect(headline.text).toMatch(/^Since Wed 11 Mar, \d+ of 12 measurements deviate from this patient's baseline: /);
    expect(headline.text).toContain('Resting heart rate');
  });

  test('says how many nights had data when some are missing', () => {
    const output = { ...out(missing), days_with_data: 5 };
    expect(explainHeadline(output).text).toContain('Data on 5 of 7 nights.');
  });

  test('a patient without deviations gets a calm statement', () => {
    const headline = explainHeadline(out(stable));
    expect(headline.tone).toBe('stable');
    expect(headline.text).toMatch(/^No measurement deviates from this patient's baseline/);
  });
});
