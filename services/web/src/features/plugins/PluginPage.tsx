import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE_PATH } from '@/api/defaultApi';
import { useTheme } from '@/context/ThemeContext';
import { pluginsApi } from './api';

type PluginPageProps = {
  plugin: string;
  /** of the entry in the plugin list */
  id: string;
  title: string;
  caseToken: string;
};

/**
 * A page that the plugin brings itself. It is foreign code: the sandbox gives it no session and no access to this app or
 * the API, so it sees only what it is sent here. It says "page-ready" and gets the patient's data and the theme as messages (gitops/ADDING-A-PLUGIN.md).
 */
export function PluginPage({ plugin, id, title, caseToken }: PluginPageProps) {
  const { isDark } = useTheme();
  const frameRef = useRef<HTMLIFrameElement>(null);
  const [ready, setReady] = useState(false);
  const [answer, setAnswer] = useState<object | null>(null);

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
    if (ready) send({ theme: isDark ? 'dark' : 'light' });
  }, [ready, isDark, send]);
  useEffect(() => {
    if (ready && answer) send(answer);
  }, [ready, answer, send]);

  return (
    <>
      {ready ? null : (
        <p role="status" className="absolute inset-x-0 top-10 m-0 text-center text-sm text-muted-foreground">
          Loading…
        </p>
      )}
      <iframe
        ref={frameRef}
        src={`${API_BASE_PATH}/plugins/${plugin}/page/${id}`}
        title={title}
        sandbox="allow-scripts"
        className="relative h-full w-full border-0"
      />
    </>
  );
}
