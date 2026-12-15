import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type { EChartsOption } from 'echarts';

type EChartBoxProps = {
  option: EChartsOption;
  height?: number;
  group?: string;
  isDark?: boolean;
  showZoomControls?: boolean;
  className?: string;
};

export function EChartBox({
  option,
  height = 250,
  group,
  isDark = false,
  showZoomControls = false,
  className = '',
}: EChartBoxProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const [isZoomed, setIsZoomed] = useState(false);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const instance = echarts.init(el, isDark ? 'dark' : undefined, {
      renderer: 'svg',
    });
    if (group) {
      instance.group = group;
      echarts.connect(group);
    }
    chartRef.current = instance;

    const syncZoomState = () => {
      if (instance.isDisposed()) return;
      const opt = instance.getOption() as {
        dataZoom?: Array<{ start?: number; end?: number }>;
      };
      const zoomed = (opt.dataZoom ?? []).some(
        (dz) =>
          (typeof dz.start === 'number' && dz.start > 0.5) ||
          (typeof dz.end === 'number' && dz.end < 99.5),
      );
      setIsZoomed(zoomed);
    };
    instance.on('datazoom', syncZoomState);
    instance.on('restore', () => setIsZoomed(false));
    instance.getZr().on('dblclick', () => {
      if (!instance.isDisposed()) {
        instance.dispatchAction({ type: 'restore' });
        setIsZoomed(false);
      }
    });

    const ro = new ResizeObserver(() => {
      if (chartRef.current && !chartRef.current.isDisposed()) {
        chartRef.current.resize();
      }
    });
    ro.observe(el);

    // Let normal page scrolling pass through when Ctrl/Meta is not held
    const onWheelCapture = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) {
        e.stopPropagation();
      }
    };
    el.addEventListener('wheel', onWheelCapture, { capture: true, passive: true });

    return () => {
      el.removeEventListener('wheel', onWheelCapture, { capture: true });
      ro.disconnect();
      instance.dispose();
      chartRef.current = null;
    };
  }, [group, isDark]);

  useEffect(() => {
    const instance = chartRef.current;
    if (!instance || instance.isDisposed()) return;
    setIsZoomed(false);
    instance.setOption(
      {
        backgroundColor: 'transparent',
        ...option,
      },
      { notMerge: true },
    );
  }, [option, isDark]);

  const handleResetZoom = () => {
    const instance = chartRef.current;
    if (!instance || instance.isDisposed()) return;
    instance.dispatchAction({ type: 'restore' });
    setIsZoomed(false);
  };

  const handleZoomStep = (factor: number) => {
    const instance = chartRef.current;
    if (!instance || instance.isDisposed()) return;
    const opt = instance.getOption() as {
      dataZoom?: Array<{ start?: number; end?: number }>;
    };
    const dz = opt.dataZoom?.[0];
    const start = typeof dz?.start === 'number' ? dz.start : 0;
    const end = typeof dz?.end === 'number' ? dz.end : 100;
    const span = Math.max(0.01, end - start);
    const center = (start + end) / 2;
    const nextSpan = Math.min(100, Math.max(0.05, span * factor));
    let nextStart = center - nextSpan / 2;
    let nextEnd = center + nextSpan / 2;
    if (nextStart < 0) {
      nextEnd = Math.min(100, nextEnd - nextStart);
      nextStart = 0;
    }
    if (nextEnd > 100) {
      nextStart = Math.max(0, nextStart - (nextEnd - 100));
      nextEnd = 100;
    }
    if (nextStart <= 0.5 && nextEnd >= 99.5) {
      handleResetZoom();
      return;
    }
    instance.dispatchAction({ type: 'dataZoom', start: nextStart, end: nextEnd });
  };

  return (
    <div className={`relative w-full select-none ${className}`}>
      {isZoomed || showZoomControls ? (
        <div className="absolute left-11 top-0 z-10 inline-flex items-center gap-0.5 rounded border border-border/60 bg-background/80 px-0.5 py-0.5 text-[10px] font-medium text-muted-foreground backdrop-blur-sm">
          <button
            type="button"
            onClick={() => handleZoomStep(0.5)}
            title="Zoom in"
            className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted/80 hover:text-foreground"
          >
            +
          </button>
          <button
            type="button"
            disabled={!isZoomed}
            onClick={() => handleZoomStep(2)}
            title="Zoom out"
            className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted/80 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
          >
            -
          </button>
          {isZoomed ? (
            <button
              type="button"
              onClick={handleResetZoom}
              title="Reset zoom (or double-click chart)"
              className="rounded px-1 py-0.5 hover:bg-muted/80 hover:text-foreground"
            >
              Reset
            </button>
          ) : null}
        </div>
      ) : null}
      <div ref={containerRef} style={{ height }} className="w-full" />
    </div>
  );
}
