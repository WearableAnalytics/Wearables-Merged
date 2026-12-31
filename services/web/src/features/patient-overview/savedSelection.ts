import { useCallback, useState } from 'react';

export const MAX_PATIENTS = 64;

const storageKey = (userId: string) => `wearables.patientOverview.${userId}`;

/** Removes repeated IDs and keeps to the limit. */
export const limitSelection = (caseIds: string[]): string[] =>
  [...new Set(caseIds)].slice(0, MAX_PATIENTS);

export function loadSelection(userId: string): string[] {
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(storageKey(userId)) ?? '[]');
    if (!Array.isArray(stored)) return [];
    return limitSelection(stored.filter((id): id is string => typeof id === 'string' && id !== ''));
  } catch {
    return [];
  }
}

/** Stores case IDs only, never names. */
export function saveSelection(userId: string, caseIds: string[]): void {
  try {
    window.localStorage.setItem(storageKey(userId), JSON.stringify(caseIds));
  } catch {
    // Storage is full or blocked: the selection then lasts until the page is closed.
  }
}

/** The chosen case IDs of this user, in the order of the tiles. */
export function useSavedSelection(userId: string): [string[], (caseIds: string[]) => void] {
  const [state, setState] = useState(() => ({ userId, caseIds: loadSelection(userId) }));

  let current = state;
  if (state.userId !== userId) {
    current = { userId, caseIds: loadSelection(userId) };
    setState(current);
  }

  const setSelection = useCallback(
    (caseIds: string[]) => {
      const limited = limitSelection(caseIds);
      saveSelection(userId, limited);
      setState({ userId, caseIds: limited });
    },
    [userId],
  );

  return [current.caseIds, setSelection];
}
