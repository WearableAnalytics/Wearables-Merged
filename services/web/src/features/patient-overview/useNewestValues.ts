import { useCallback, useEffect, useRef, useState } from 'react';
import { pickNewestVitals, type NewestVitals } from './newestVitals';
import type { FetchNewestValues } from './types';

export const REFRESH_MS = 60_000;
const NO_ANSWER_MS = 30_000;

export type NewestValues = {
  /** Without an entry, the case is still loading. */
  byCase: Map<string, NewestVitals | 'not_found'>;
  updatedAt: string | null;
  connectionLostSince: number | null;
};

const NOTHING_YET: NewestValues = { byCase: new Map(), updatedAt: null, connectionLostSince: null };

type Refresh = () => void;
const DO_NOTHING: Refresh = () => {};

/**
 * Asks for the newest values once, and with `autoUpdate` every minute while the tab is visible.
 * Old values stay if that fails. `refresh` asks now, unless an answer is still on its way.
 */
export function useNewestValues(
  caseIds: string[],
  fetchNewest: FetchNewestValues,
  autoUpdate: boolean,
): NewestValues & { refresh: Refresh } {
  const [values, setValues] = useState<NewestValues>(NOTHING_YET);
  const refreshRef = useRef<Refresh>(DO_NOTHING);
  const refresh = useCallback(() => refreshRef.current(), []);
  // A new order of the tiles needs no new request
  const request = JSON.stringify([...caseIds].sort());

  useEffect(() => {
    const ids = JSON.parse(request) as string[];
    if (ids.length === 0) return;
    let pending: AbortController | null = null;

    const load = async () => {
      if (pending) return;
      const controller = new AbortController();
      pending = controller;
      const { signal } = controller;
      try {
        const { generatedAt, cases } = await Promise.race([
          fetchNewest(ids, signal),
          rejectAfter(NO_ANSWER_MS, signal),
        ]);
        if (signal.aborted) return;
        const readAt = Date.parse(generatedAt);
        setValues({
          byCase: new Map(
            cases.map((item) => [
              item.caseId,
              item.status === 'ok' ? pickNewestVitals(item.items, readAt) : 'not_found',
            ]),
          ),
          updatedAt: generatedAt,
          connectionLostSince: null,
        });
      } catch {
        if (signal.aborted) return;
        setValues((previous) => ({
          ...previous,
          connectionLostSince: previous.connectionLostSince ?? Date.now(),
        }));
      }
      controller.abort(); // also stops the timer, or a request that took too long
      pending = null;
    };

    refreshRef.current = () => void load();
    void load();
    return () => {
      refreshRef.current = DO_NOTHING;
      pending?.abort();
    };
  }, [request, fetchNewest]);

  useEffect(() => {
    if (!autoUpdate) return;
    const refreshIfVisible = () => {
      if (!document.hidden) refresh();
    };
    refreshIfVisible(); // does nothing right after opening, when the first request is on its way
    const timer = window.setInterval(refreshIfVisible, REFRESH_MS);
    document.addEventListener('visibilitychange', refreshIfVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refreshIfVisible);
    };
  }, [autoUpdate, refresh]);

  return { ...values, refresh };
}

const rejectAfter = (ms: number, signal: AbortSignal) =>
  new Promise<never>((_, reject) => {
    const timer = window.setTimeout(() => reject(new Error('No answer')), ms);
    signal.addEventListener('abort', () => window.clearTimeout(timer));
  });
