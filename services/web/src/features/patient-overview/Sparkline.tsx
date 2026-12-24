import { cn } from '@/lib/utils';
import { getSparkline } from './sparklineShape';
import type { Reading } from './types';

type SparklineProps = {
  /** Oldest first. */
  readings: Reading[];
  endMs: number;
  className?: string;
};

/** The heart rate of the last hour as a small line without axes, after Edward Tufte. */
export function Sparkline({ readings, endMs, className }: SparklineProps) {
  const shape = getSparkline(readings, endMs);
  if (!shape) return null;
  const low = Math.round(shape.low);
  const high = Math.round(shape.high);
  return (
    <svg
      role="img"
      aria-label={`Last hour: ${low === high ? low : `${low} to ${high}`} bpm`}
      viewBox="0 0 100 100"
      preserveAspectRatio="none"
      className={cn('overflow-visible', className)}
    >
      <path
        d={shape.paths.join('')}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
