export function loadSessionValue<T>(key: string, fallback: T): T {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as { value?: T };
    return parsed && 'value' in parsed ? (parsed.value as T) : fallback;
  } catch {
    return fallback;
  }
}

export function saveSessionValue<T>(key: string, value: T): void {
  try {
    window.sessionStorage.setItem(key, JSON.stringify({ value }));
  } catch {
  }
}

export function loadCaseCustomRange(caseId?: string): { start: Date; end: Date } | null {
  if (!caseId) return null;
  const raw = loadSessionValue<{ start: string; end: string } | null>(
    `wearables.dashboard.case.${caseId}.customRange`,
    null,
  );
  if (!raw) return null;
  const start = new Date(raw.start);
  const end = new Date(raw.end);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || start >= end) return null;
  return { start, end };
}

export function saveCaseCustomRange(
  caseId: string | undefined,
  range: { start: Date; end: Date } | null,
): void {
  if (!caseId) return;
  const key = `wearables.dashboard.case.${caseId}.customRange`;
  if (!range) {
    try {
      window.sessionStorage.removeItem(key);
    } catch {
      // ignore
    }
    return;
  }
  saveSessionValue(key, { start: range.start.toISOString(), end: range.end.toISOString() });
}

export type RangePreset = {
  label: string;
  days: number;
};

const CUSTOM_PRESETS_KEY = 'wearables.dashboard.customPresets';

export function loadCustomRangePresets(): RangePreset[] {
  try {
    const raw = window.localStorage.getItem(CUSTOM_PRESETS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (p): p is RangePreset =>
        Boolean(p) &&
        typeof p.label === 'string' &&
        p.label.trim().length > 0 &&
        typeof p.days === 'number' &&
        Number.isFinite(p.days) &&
        p.days > 0,
    );
  } catch {
    return [];
  }
}

export function saveCustomRangePresets(presets: RangePreset[]): void {
  try {
    window.localStorage.setItem(CUSTOM_PRESETS_KEY, JSON.stringify(presets));
  } catch {
    // ignore
  }
}
