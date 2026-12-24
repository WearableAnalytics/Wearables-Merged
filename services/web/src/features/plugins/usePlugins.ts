import { useEffect, useState } from 'react';
import { pluginsApi, type Plugin } from './api';

/** The plugins the user may see; null while loading. `error` is set if the list could not be loaded. */
export function usePlugins(): { plugins: Plugin[] | null; error: string | null } {
  const [plugins, setPlugins] = useState<Plugin[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    pluginsApi
      .list()
      .then((list) => {
        if (!cancelled) setPlugins(list);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'The analyses could not be loaded.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return { plugins, error };
}
