import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type { EChartsOption } from 'echarts';

type EChartBoxProps = {
  option: EChartsOption;
  height?: number;
  group?: string;
  isDark?: boolean;
  className?: string;
};

export function EChartBox({
  option,
  height = 250,
  group,
  isDark = false,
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

    return () => {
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

  return (
    <div className={`relative w-full select-none ${className}`}>
      {isZoomed ? (
        <button
          type="button"
          onClick={handleResetZoom}
          className="absolute right-2 top-1 z-10 rounded-md border border-border bg-background/90 px-2 py-0.5 text-[11px] font-medium text-muted-foreground shadow-sm backdrop-blur transition-colors hover:text-foreground"
        >
          Reset zoom
        </button>
      ) : null}
      <div ref={containerRef} style={{ height }} className="w-full" />
    </div>
  );
}
