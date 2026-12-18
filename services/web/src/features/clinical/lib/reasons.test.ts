import { describe, expect, test } from 'vitest';
import reports from '@fixtures/scheduler/reports.json';
import type { Report } from '../types';
import { missingLine, notificationLine, notMeasuredLine, reasonLine } from './reasons';

const patients = (reports as Report[])[0].output!.patients;

describe('a reason is one short line: the condition and the values', () => {
  test('a condition against the own baseline', () => {
    expect(reasonLine(patients[0].reasons[0])).toBe('Resting heart rate ≥ +2 SD, 2 nights in a row: 71 → 77 → 84');
  });

  test('a condition against a fixed value', () => {
    expect(reasonLine(patients[0].reasons[2])).toBe('SpO2 ≤ 92 %: 92');
  });

  test('stays within 80 characters', () => {
    for (const p of patients) for (const r of p.reasons) expect(reasonLine(r).length).toBeLessThanOrEqual(80);
  });
});

describe('missing and unmeasured values are said apart from the reasons', () => {
  test('missing nights', () => {
    expect(missingLine('spo2', ['2026-03-14'])).toBe('SpO2 missing on 14 Mar');
  });

  test('measurements the device does not offer', () => {
    expect(notMeasuredLine(['skin_temp_delta', 'spo2'])).toBe('Device does not measure: Skin temperature change, SpO2');
  });
});

describe('whether a deviating patient was notified, in words', () => {
  const p = patients[0];
  test.each([
    [true, null, 'Notified'],
    [false, 'cooldown', 'Already sent within the cooldown'],
    [false, 'already_notified', 'Already sent for this night'],
    [false, 'stale_data', 'Not sent: no data for the night before the shift'],
    [false, 'something_new', 'something_new'],
    [false, null, null],
  ])('notified=%s, reason %s', (notified, reason, line) => {
    expect(notificationLine({ ...p, notified, not_notified: reason })).toBe(line);
  });
});
