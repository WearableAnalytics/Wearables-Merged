import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { usePageLoadingState } from '@/lib/pageLoading';

/**
 * Whole-page top horizontal loading indicator
 */
export function PageLoadingBar() {
  const { pathname } = useLocation();
  const { active, progress } = usePageLoadingState();

  const [visible, setVisible] = useState(false);
  const [fading, setFading] = useState(false);
  const [percent, setPercent] = useState(0);

  const prevPathRef = useRef(pathname);
  const activeRef = useRef(active);
  activeRef.current = active;
  const finishTimerRef = useRef<number | null>(null);
  const fadeTimerRef = useRef<number | null>(null);
  const routeTimerRef = useRef<number | null>(null);

  const clearTimers = () => {
    if (finishTimerRef.current !== null) {
      window.clearTimeout(finishTimerRef.current);
      finishTimerRef.current = null;
    }
    if (fadeTimerRef.current !== null) {
      window.clearTimeout(fadeTimerRef.current);
      fadeTimerRef.current = null;
    }
  };

  // Trigger a progress bar on route transitions
  useEffect(() => {
    if (prevPathRef.current === pathname) return;
    prevPathRef.current = pathname;

    if (routeTimerRef.current !== null) {
      window.clearTimeout(routeTimerRef.current);
      routeTimerRef.current = null;
    }

    clearTimers();
    setFading(false);
    setVisible(true);
    setPercent((prev) => (prev > 15 && prev < 90 ? prev : 28));

    routeTimerRef.current = window.setTimeout(() => {
      routeTimerRef.current = null;
      if (!activeRef.current) {
        setPercent(100);
        finishTimerRef.current = window.setTimeout(() => {
          setFading(true);
          fadeTimerRef.current = window.setTimeout(() => {
            setVisible(false);
            setFading(false);
            setPercent(0);
          }, 220);
        }, 140);
      }
    }, 180);
  }, [pathname]);

  // React to tracked async loading state
  useEffect(() => {
    if (active) {
      clearTimers();
      setFading(false);
      setVisible(true);
      if (typeof progress === 'number') {
        const target = Math.max(8, Math.min(98, Math.round(progress * 100)));
        setPercent((prev) => Math.max(prev, target));
      } else {
        setPercent((prev) => (prev > 12 && prev < 92 ? prev : 18));
      }
      return;
    }

    // Loading finished, complete bar to 100% then fade out
    if (visible && routeTimerRef.current === null) {
      setPercent(100);
      finishTimerRef.current = window.setTimeout(() => {
        setFading(true);
        fadeTimerRef.current = window.setTimeout(() => {
          setVisible(false);
          setFading(false);
          setPercent(0);
        }, 220);
      }, 150);
    }
  }, [active, progress, visible]);

  // NProgress-style asymptotic trickle
  useEffect(() => {
    if (!active || typeof progress === 'number') return;

    const interval = window.setInterval(() => {
      setPercent((prev) => {
        if (prev >= 92) return prev;
        const step = prev < 40 ? 9 : prev < 70 ? 5 : prev < 85 ? 2 : 0.8;
        return Math.min(92, prev + step);
      });
    }, 260);

    return () => window.clearInterval(interval);
  }, [active, progress]);

  useEffect(() => {
    return () => {
      clearTimers();
      if (routeTimerRef.current !== null) {
        window.clearTimeout(routeTimerRef.current);
      }
    };
  }, []);

  if (!visible) {
    return null;
  }

  return (
    <div
      role="progressbar"
      aria-label="Page loading"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(percent)}
      className={`pointer-events-none fixed inset-x-0 top-0 z-[70] h-[2.5px] overflow-hidden transition-opacity duration-200 ${
        fading ? 'opacity-0' : 'opacity-100'
      }`}
    >
      <div
        className="relative h-full bg-sky-500 dark:bg-sky-400 transition-[width] duration-200 ease-out"
        style={{ width: `${percent}%` }}
      >
        <div className="absolute right-0 top-0 h-full w-20 bg-gradient-to-r from-transparent to-sky-300/90 shadow-[0_0_10px_rgba(56,189,248,0.85)]" />
      </div>
    </div>
  );
}
