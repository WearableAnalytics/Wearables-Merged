import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type { EChartsOption } from 'echarts';

type EChartBoxProps = {
  option: EChartsOption;
  height?: number;
  group?: string;
  isDark?: boolean;
  showZoomControls?: boolean;
  onZoomRangeChange?: (range: [number, number] | null) => void;
  onSeriesClick?: (params: { seriesName?: string; value?: unknown }) => void;
  className?: string;
};

function getCrispPixelStep(): number {
  const dpr = typeof window !== 'undefined' && window.devicePixelRatio > 0 ? window.devicePixelRatio : 1;
  // Fix against blurry text in charts (espacially for Chromium)
  for (let step = 1; step <= 8; step += 1) {
    if (Math.abs(step * dpr - Math.round(step * dpr)) < 0.01) {
      return step;
    }
  }
  return 1;
}

function snapTooltipPosition(
  point: [number, number],
  _params: unknown,
  _dom: HTMLElement | null,
  _rect: unknown,
  size: { contentSize: [number, number]; viewSize: [number, number] },
): [number, number] {
  const [px, py] = point;
  const [contentW, contentH] = size.contentSize;
  const [viewW, viewH] = size.viewSize;
  const pad = 8;
  const offset = 14;
  let x = px + offset;
  if (x + contentW + pad > viewW) {
    x = px - contentW - offset;
  }
  x = Math.max(pad, Math.min(x, Math.max(pad, viewW - contentW - pad)));
  let y = py - contentH / 2;
  y = Math.max(pad, Math.min(y, Math.max(pad, viewH - contentH - pad)));
  const step = getCrispPixelStep();
  return [Math.round(x / step) * step, Math.round(y / step) * step];
}

export function EChartBox({
  option,
  height = 250,
  group,
  isDark = false,
  showZoomControls = false,
  onZoomRangeChange,
  onSeriesClick,
  className = '',
}: EChartBoxProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const [isZoomed, setIsZoomed] = useState(false);
  const onZoomRangeRef = useRef(onZoomRangeChange);
  onZoomRangeRef.current = onZoomRangeChange;
  const onSeriesClickRef = useRef(onSeriesClick);
  onSeriesClickRef.current = onSeriesClick;
  const zoomWindowRef = useRef<[number, number] | null>(null);
  const prevAxisKeyRef = useRef<string | null>(null);
  const zoomDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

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
        dataZoom?: Array<{
          start?: number;
          end?: number;
          startValue?: number;
          endValue?: number;
        }>;
        xAxis?: Array<{ type?: string; min?: number; max?: number }>;
      };
      const dz = opt.dataZoom?.[0];
      const zoomed = (opt.dataZoom ?? []).some(
        (item) =>
          (typeof item.start === 'number' && item.start > 0.5) ||
          (typeof item.end === 'number' && item.end < 99.5),
      );
      setIsZoomed(zoomed);
      if (zoomed && typeof dz?.start === 'number' && typeof dz?.end === 'number') {
        zoomWindowRef.current = [dz.start, dz.end];
      } else if (!zoomed) {
        zoomWindowRef.current = null;
      }

      if (zoomDebounceRef.current) {
        clearTimeout(zoomDebounceRef.current);
      }
      zoomDebounceRef.current = setTimeout(() => {
        if (!zoomed) {
          onZoomRangeRef.current?.(null);
          return;
        }
        // Only time-range zoom callbacks for time axes
        if (opt.xAxis?.[0]?.type !== 'time') {
          return;
        }
        let sVal = typeof dz?.startValue === 'number' ? dz.startValue : Number.NaN;
        let eVal = typeof dz?.endValue === 'number' ? dz.endValue : Number.NaN;
        if (!Number.isFinite(sVal) || !Number.isFinite(eVal)) {
          const xMin = opt.xAxis?.[0]?.min;
          const xMax = opt.xAxis?.[0]?.max;
          if (
            typeof xMin === 'number' &&
            typeof xMax === 'number' &&
            typeof dz?.start === 'number' &&
            typeof dz?.end === 'number'
          ) {
            const span = xMax - xMin;
            sVal = xMin + (dz.start / 100) * span;
            eVal = xMin + (dz.end / 100) * span;
          }
        }
        if (Number.isFinite(sVal) && Number.isFinite(eVal) && eVal > sVal) {
          onZoomRangeRef.current?.([sVal, eVal]);
        }
      }, 350);
    };
    instance.on('datazoom', syncZoomState);
    instance.on('click', (params: { seriesName?: string; value?: unknown }) => {
      onSeriesClickRef.current?.(params);
    });
    instance.on('restore', () => {
      zoomWindowRef.current = null;
      setIsZoomed(false);
      onZoomRangeRef.current?.(null);
    });
    instance.getZr().on('dblclick', () => {
      if (!instance.isDisposed()) {
        zoomWindowRef.current = null;
        instance.dispatchAction({ type: 'restore' });
        setIsZoomed(false);
        onZoomRangeRef.current?.(null);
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
      if (zoomDebounceRef.current) {
        clearTimeout(zoomDebounceRef.current);
      }
      el.removeEventListener('wheel', onWheelCapture, { capture: true });
      ro.disconnect();
      instance.dispose();
      chartRef.current = null;
    };
  }, [group, isDark]);

  useEffect(() => {
    const instance = chartRef.current;
    if (!instance || instance.isDisposed()) return;
    const xAxisOpt = Array.isArray(option.xAxis) ? option.xAxis[0] : option.xAxis;
    const axisKey = `${String((xAxisOpt as { min?: unknown } | undefined)?.min ?? '')}-${String(
      (xAxisOpt as { max?: unknown } | undefined)?.max ?? '',
    )}`;
    const axisChanged = prevAxisKeyRef.current !== null && prevAxisKeyRef.current !== axisKey;
    prevAxisKeyRef.current = axisKey;

    if (axisChanged) {
      zoomWindowRef.current = null;
      setIsZoomed(false);
    }

    const savedZoom = !axisChanged ? zoomWindowRef.current : null;
    const baseOption: EChartsOption =
      savedZoom && Array.isArray(option.dataZoom) && option.dataZoom.length > 0
        ? {
          ...option,
          dataZoom: option.dataZoom.map((dz) => ({
            ...dz,
            start: savedZoom[0],
            end: savedZoom[1],
          })),
        }
        : option;

    const rawTooltip = baseOption.tooltip;
    const patchedTooltip =
      rawTooltip && !Array.isArray(rawTooltip) && typeof rawTooltip === 'object'
        ? {
          transitionDuration: 0,
          position: snapTooltipPosition,
          ...rawTooltip,
        }
        : rawTooltip;

    instance.setOption(
      {
        backgroundColor: 'transparent',
        ...baseOption,
        ...(patchedTooltip ? { tooltip: patchedTooltip } : {}),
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

  const hasDataZoom = Array.isArray(option.dataZoom)
    ? option.dataZoom.length > 0
    : Boolean(option.dataZoom);

  return (
    <div className={`relative w-full select-none ${className}`}>
      {hasDataZoom && (isZoomed || showZoomControls) ? (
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
