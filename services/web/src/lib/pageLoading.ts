import { useEffect, useRef, useSyncExternalStore } from 'react';

export type PageLoadingSnapshot = {
  active: boolean;
  progress: number | null;
};

const activeLoaders = new Map<symbol, number | null>();
const listeners = new Set<() => void>();

let cachedSnapshot: PageLoadingSnapshot = { active: false, progress: null };

function recomputeSnapshot() {
  if (activeLoaders.size === 0) {
    cachedSnapshot = { active: false, progress: null };
    return;
  }

  let determinateSum = 0;
  let determinateCount = 0;
  for (const val of activeLoaders.values()) {
    if (typeof val === 'number' && Number.isFinite(val)) {
      determinateSum += Math.max(0, Math.min(1, val));
      determinateCount += 1;
    }
  }

  cachedSnapshot = {
    active: true,
    progress: determinateCount > 0 ? determinateSum / determinateCount : null,
  };
}

function emit() {
  recomputeSnapshot();
  for (const listener of listeners) {
    listener();
  }
}

export function subscribePageLoading(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getPageLoadingSnapshot(): PageLoadingSnapshot {
  return cachedSnapshot;
}

export function usePageLoadingState(): PageLoadingSnapshot {
  return useSyncExternalStore(
    subscribePageLoading,
    getPageLoadingSnapshot,
    getPageLoadingSnapshot,
  );
}

/**
 * Registers an async loading state with global top PageLoadingBar
 */
export function usePageLoading(active: boolean, progress?: number | null) {
  const tokenRef = useRef<symbol | null>(null);

  useEffect(() => {
    if (!active) {
      if (tokenRef.current) {
        activeLoaders.delete(tokenRef.current);
        tokenRef.current = null;
        emit();
      }
      return;
    }

    if (!tokenRef.current) {
      tokenRef.current = Symbol('page-loading');
    }
    const normalized =
      typeof progress === 'number' && Number.isFinite(progress)
        ? Math.max(0, Math.min(1, progress))
        : null;
    activeLoaders.set(tokenRef.current, normalized);
    emit();
  }, [active, progress]);

  useEffect(() => {
    return () => {
      if (tokenRef.current) {
        activeLoaders.delete(tokenRef.current);
        tokenRef.current = null;
        emit();
      }
    };
  }, []);
}
