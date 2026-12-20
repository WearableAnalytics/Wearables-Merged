import type { Reason, ReviewPatient } from '../types';
import { fmtNumber, fmtShortDay } from './format';
import { metricLabel, metricUnit } from './vocabulary';

const signed = (z: number) => `${z > 0 ? '+' : z < 0 ? '−' : ''}${Math.abs(z)}`;

/** "Resting heart rate ≥ +2 SD, 2 nights in a row: 71 → 77 → 84" */
export function reasonLine(r: Reason): string {
  const op = r.op === '>=' ? '≥' : '≤';
  const threshold = r.z !== null ? `${signed(r.z)} SD` : `${fmtNumber(r.value)} ${metricUnit(r.signal)}`;
  const run = r.persistence_nights > 1 ? `, ${r.persistence_nights} nights in a row` : '';
  return `${metricLabel(r.signal)} ${op} ${threshold}${run}: ${r.values.map(fmtNumber).join(' → ')}`;
}

export function missingLine(metric: string, days: string[]): string {
  return `${metricLabel(metric)} missing on ${days.map(fmtShortDay).join(', ')}`;
}

export function notMeasuredLine(metrics: string[]): string {
  return `Device does not measure: ${metrics.map(metricLabel).join(', ')}`;
}

const NOT_NOTIFIED: Record<string, string> = {
  chat: 'Not sent: run by hand',
  muted: 'Not sent: rule muted',
  cooldown: 'Already sent within the cooldown',
  already_notified: 'Already sent for this night',
  stale_data: 'Not sent: no data for the night before the shift',
  notify_off: 'Not sent: notifications off',
  rule_paused: 'Not sent: rule paused',
  rule_draft: 'Not sent: rule not active yet',
  rule_archived: 'Not sent: rule archived',
};

/** Whether a patient was notified, or why not; an unknown reason is shown as it came. */
export function notificationLine(p: Pick<ReviewPatient, 'notified' | 'not_notified'>): string | null {
  if (p.notified) return 'Notified';
  return p.not_notified ? NOT_NOTIFIED[p.not_notified] ?? p.not_notified : null;
}
