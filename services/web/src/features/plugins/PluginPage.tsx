import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE_PATH } from '@/api/defaultApi';
import { useTheme } from '@/context/ThemeContext';
import { cn } from '@/lib/utils';
import { pluginsApi } from './api';

type PluginPageProps = {
  plugin: string;
  /** of the entry in the plugin list */
  id: string;
  title: string;
  caseToken: string;
  /** asks for new data every 30 seconds while the browser tab is visible */
  live: boolean;
};

const UPDATE_MS = 30_000;
/** after this time without "page-ready" the user learns that something is wrong */
const SLOW_MS = 15_000;

/**
 * A page that the plugin brings itself. It is foreign code: the sandbox gives it no session and no access to this app or
 * the API, so it sees only what it is sent here. It says "page-ready" and gets the patient's data and the theme as messages (gitops/ADDING-A-PLUGIN.md).
 */
export function PluginPage({ plugin, id, title, caseToken, live }: PluginPageProps) {
  const { isDark } = useTheme();
  const frameRef = useRef<HTMLIFrameElement>(null);
  const [ready, setReady] = useState(false);
  const [slow, setSlow] = useState(false);
  const [answer, setAnswer] = useState<object | null>(null);
  const [outdated, setOutdated] = useState(false);

  const send = useCallback((message: object) => {
    // The sandboxed page has no origin that could be named here.
    frameRef.current?.contentWindow?.postMessage({ type: 'platform-data', ...message }, '*');
  }, []);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source === frameRef.current?.contentWindow && event.data?.type === 'page-ready') setReady(true);
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, []);

  useEffect(() => {
    if (ready) return;
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [ready]);

  useEffect(() => {
    let cancelled = false;
    pluginsApi
      .pageData(plugin, id, caseToken)
      .catch((error: Error) => ({ error: error.message }))
      .then((result) => {
        if (!cancelled) setAnswer(result);
      });
    return () => {
      cancelled = true;
    };
  }, [plugin, id, caseToken]);

  useEffect(() => {
    if (!live) return;
    let cancelled = false;
    const timer = setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      pluginsApi.pageData(plugin, id, caseToken).then(
        (result) => {
          if (cancelled) return;
          setAnswer(result);
          setOutdated(false);
        },
        // the page keeps what it shows
        () => !cancelled && setOutdated(true),
      );
    }, UPDATE_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
      setOutdated(false);
    };
  }, [live, plugin, id, caseToken]);

  useEffect(() => {
    if (ready) send({ theme: isDark ? 'dark' : 'light' });
  }, [ready, isDark, send]);
  useEffect(() => {
    if (ready && answer) send(answer);
  }, [ready, answer, send]);

  const failure = answer && 'error' in answer ? String(answer.error) : null;

  return (
    <>
      {ready ? null : (
        <p role="status" className="absolute inset-x-0 top-10 z-10 m-0 px-6 text-center text-sm text-muted-foreground">
          {failure || slow
            ? `This page is not shown. ${failure ?? 'The plugin did not answer.'} Close it and open it again in a few minutes.`
            : 'Loading…'}
        </p>
      )}
      {outdated ? (
        <p role="status" className="absolute inset-x-0 top-2 z-10 m-0 text-center text-sm font-medium text-destructive">
          The update failed. You see the earlier results.
        </p>
      ) : null}
      <iframe
        ref={frameRef}
        src={`${API_BASE_PATH}/plugins/${plugin}/page/${id}`}
        title={title}
        sandbox="allow-scripts"
        // until the page answers, the frame may hold only the raw error of the API
        className={cn('relative h-full w-full border-0', !ready && 'opacity-0')}
      />
    </>
  );
}
