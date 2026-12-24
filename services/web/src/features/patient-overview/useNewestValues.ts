import { useEffect, useState } from 'react';
import { pickNewestVitals, type NewestVitals } from './newestVitals';
import type { FetchNewestValues } from './types';

export const REFRESH_MS = 30_000;

export type NewestValues = {
  /** Without an entry, the case is still loading. */
  byCase: Map<string, NewestVitals | 'not_found'>;
  updatedAt: string | null;
  connectionLostSince: number | null;
};

const NOTHING_YET: NewestValues = { byCase: new Map(), updatedAt: null, connectionLostSince: null };

/** Asks for the newest values every 30 seconds while the tab is visible. Old values stay if that fails. */
export function useNewestValues(caseIds: string[], fetchNewest: FetchNewestValues): NewestValues {
  const [values, setValues] = useState<NewestValues>(NOTHING_YET);
  // A new order of the tiles needs no new request
  const request = JSON.stringify([...caseIds].sort());

  useEffect(() => {
    const ids = JSON.parse(request) as string[];
    if (ids.length === 0) return;
    let pending: AbortController | null = null;

    const markLost = () =>
      setValues((previous) => ({
        ...previous,
        connectionLostSince: previous.connectionLostSince ?? Date.now(),
      }));

    const load = async () => {
      pending?.abort();
      const controller = new AbortController();
      pending = controller;
      try {
        const { generatedAt, cases } = await fetchNewest(ids, controller.signal);
        if (controller.signal.aborted) return;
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
        if (controller.signal.aborted) return;
        markLost();
      }
      pending = null;
    };

    const refresh = () => {
      if (document.hidden) return;
      if (pending) markLost(); // no answer to the last request
      void load();
    };
    const refreshWhenVisible = () => {
      if (!document.hidden && !pending) void load();
    };

    void load();
    const timer = window.setInterval(refresh, REFRESH_MS);
    document.addEventListener('visibilitychange', refreshWhenVisible);
    return () => {
      pending?.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refreshWhenVisible);
    };
  }, [request, fetchNewest]);

  return values;
}
