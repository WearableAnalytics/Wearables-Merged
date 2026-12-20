import type { AiSummary, Evidence, ExplainOutput } from '../types';
import { fmtShortDay } from './format';

export type SummaryPart = { type: 'text'; text: string } | { type: 'cite'; id: string; valid: boolean };

/** Splits the model's text at [id] markers; only ids the worker listed (valid or made up) become citations. */
export function splitSummary(summary: AiSummary): SummaryPart[] {
  const valid = new Set(summary.cited_ids);
  const invalid = new Set(summary.invalid_cited_ids);
  const parts: SummaryPart[] = [];
  for (const piece of summary.text.split(/(\[[^\]]+\])/)) {
    if (!piece) continue;
    const id = piece.startsWith('[') ? piece.slice(1, -1) : null;
    if (id && (valid.has(id) || invalid.has(id))) parts.push({ type: 'cite', id, valid: valid.has(id) });
    else if (parts.at(-1)?.type === 'text') (parts.at(-1) as { text: string }).text += piece;
    else parts.push({ type: 'text', text: piece });
  }
  return parts;
}

export type ContextEntry = { id: string; kind: string; standing: boolean; day: string | null; text: string };

const CONTEXT = /^c:\d+ \(([^,]+), (\w+)\)\s*(.*)$/s;

export function contextEntry(e: Evidence): ContextEntry {
  const match = CONTEXT.exec(e.text);
  return {
    id: e.id,
    kind: match?.[2] ?? 'note',
    standing: match?.[1] === 'standing',
    day: e.day,
    text: match?.[3] ?? e.text,
  };
}

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** What a clinician reads for a citation: the measurement and the night, or the kind of note. */
export function citationLabel(id: string, out: ExplainOutput): string {
  const e = out.evidence.find((x) => x.id === id);
  if (!e) return 'Not in the data';
  if (e.kind === 'context') {
    const c = contextEntry(e);
    return c.standing || !c.day ? `Known ${c.kind}` : `${capital(c.kind)} · ${fmtShortDay(c.day)}`;
  }
  const key = id.split(':')[1];
  if (e.kind === 'series') {
    const excerpt = out.excerpts.find((x) => x.evidence_id === id);
    return `${excerpt?.label ?? key} during sleep · ${fmtShortDay(e.day!)}`;
  }
  const metric = out.metrics.find((m) => m.metric === key);
  return `${metric?.label ?? key} · ${fmtShortDay(e.day!)}`;
}
