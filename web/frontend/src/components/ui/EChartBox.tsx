import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { EChartsOption } from 'echarts';

interface EChartBoxProps {
  option: EChartsOption;
  height?: number | string;
  theme?: 'light' | 'dark';
  onChartClick?: (params: unknown) => void;
}

export const EChartBox: React.FC<EChartBoxProps> = ({
  option,
  height = 240,
  theme = 'light',
  onChartClick,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const isJsdom =
      typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent || '');
    if (isJsdom) {
      return;
    }
    const instance = echarts.init(el, undefined, { renderer: 'canvas' });
    chartRef.current = instance;

    const ro =
      typeof ResizeObserver !== 'undefined'
        ? new ResizeObserver(() => {
            instance.resize();
          })
        : null;
    ro?.observe(el);

    return () => {
      ro?.disconnect();
      instance.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const instance = chartRef.current;
    if (!instance) return;
    const reduced =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    instance.setOption(
      {
        backgroundColor: 'transparent',
        animation: !reduced,
        animationDuration: reduced ? 0 : 320,
        ...option,
      },
      { notMerge: true },
    );
  }, [option, theme]);

  useEffect(() => {
    const instance = chartRef.current;
    if (!instance || !onChartClick) return;
    instance.off('click');
    instance.on('click', onChartClick);
    return () => {
      instance.off('click');
    };
  }, [onChartClick]);

  return (
    <div
      ref={containerRef}
      style={{
        width: '100%',
        height: typeof height === 'number' ? `${height}px` : height,
      }}
    />
  );
};
