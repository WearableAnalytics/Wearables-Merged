import { describe, expect, test } from 'vitest';
import flu from '@fixtures/web/task_explain_progressive_flu.json';
import type { ExplainOutput } from '../types';
import { citationLabel, contextEntry, splitSummary } from './citations';

const out = flu.output as ExplainOutput;

describe('citations read as measurement and date, never as internal ids', () => {
  test('a daily value', () => {
    expect(citationLabel('d3:rhr', out)).toBe('Resting heart rate · 11 Mar');
  });

  test('a 5-minute series', () => {
    expect(citationLabel('s0:hr', out)).toBe('Heart rate during sleep · 14 Mar');
  });

  test('a documented context entry', () => {
    expect(citationLabel('c:1001', out)).toBe('Known condition');
  });

  test('an id not in the evidence', () => {
    expect(citationLabel('d9:xyz', out)).toBe('Not in the data');
  });

  test('the label never contains an internal id', () => {
    for (const e of out.evidence) expect(citationLabel(e.id, out)).not.toMatch(/\b[dsc]\d*:\w+/);
  });
});

describe('the summary text is split into prose and citations', () => {
  test('only listed ids become citations; other brackets stay text', () => {
    const parts = splitSummary({
      ...out.summary!,
      text: '[fake model] Up [d3:rhr] and [d9:made_up].',
      cited_ids: ['d3:rhr'],
      invalid_cited_ids: ['d9:made_up'],
    });
    expect(parts).toEqual([
      { type: 'text', text: '[fake model] Up ' },
      { type: 'cite', id: 'd3:rhr', valid: true },
      { type: 'text', text: ' and ' },
      { type: 'cite', id: 'd9:made_up', valid: false },
      { type: 'text', text: '.' },
    ]);
  });
});

describe('context entries', () => {
  test('lose the id prefix and keep kind and text', () => {
    const entry = contextEntry(out.evidence.find((e) => e.id === 'c:1001')!);
    expect(entry).toEqual({ id: 'c:1001', kind: 'condition', standing: true, day: null, text: 'Hypertension, treated.' });
  });
});
