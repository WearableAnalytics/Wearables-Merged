import type { ExplainOutput } from '../types';
import { fmtDay } from './format';

export type Headline = { tone: 'deviates' | 'stable'; text: string };

/** One line on top of the answer, derived from the verdicts alone, so it never depends on the model. */
export function explainHeadline(out: ExplainOutput): Headline {
  const measured = out.metrics.filter((m) => m.kind !== null);
  const deviating = measured.filter((m) => m.days.some((d) => d.verdict === 'deviates'));
  const coverage = out.days_with_data < out.days ? ` Data on ${out.days_with_data} of ${out.days} nights.` : '';
  if (!deviating.length) {
    return {
      tone: 'stable',
      text: `No measurement deviates from this patient's baseline (${measured.length} measured).${coverage}`,
    };
  }
  const first = deviating
    .flatMap((m) => m.days.filter((d) => d.verdict === 'deviates').map((d) => d.day))
    .sort()[0];
  const names = deviating.map((m) => m.label).join(', ');
  return {
    tone: 'deviates',
    text: `Since ${fmtDay(first)}, ${deviating.length} of ${measured.length} measurements deviate from this patient's baseline: ${names}.${coverage}`,
  };
}
