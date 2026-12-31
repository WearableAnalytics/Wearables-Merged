import { useEffect, useState } from 'react';

const TICK_MS = 10_000;

/** The current time, so that ages keep counting between two updates. */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const tick = () => setNow(Date.now());
    const timer = window.setInterval(tick, TICK_MS);
    // Browsers slow timers down in hidden tabs
    document.addEventListener('visibilitychange', tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', tick);
    };
  }, []);

  return now;
}
