import { useEffect, useRef } from 'react';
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
    instance.setOption(
      {
        backgroundColor: 'transparent',
        ...option,
      },
      { notMerge: true },
    );
  }, [option, isDark]);

  return (
    <div
      ref={containerRef}
      style={{ height }}
      className={`w-full select-none ${className}`}
    />
  );
}
