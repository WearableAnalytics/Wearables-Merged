import type { Reading } from './types';

const HOUR_S = 3600;
/** Two missed readings of a device that measures every 5 minutes. */
const MAX_GAP_S = 11 * 60;
/** So that a change of 2 bpm does not look like a leap. */
const MIN_SPAN = 30;

export type SparklineShape = {
  /** One path per stretch without a gap, in a box of 100 × 100. */
  paths: string[];
  low: number;
  high: number;
};

const round = (value: number) => Math.round(value * 10) / 10;

/**
 * The line always covers the full hour before `endMs`, so an empty right end means that newer
 * readings are missing. It is never drawn across a gap. Without two readings there is no line.
 */
export function getSparkline(readings: Reading[], endMs: number): SparklineShape | null {
  const end = endMs / 1000;
  const inHour = readings.filter(([time]) => time <= end && end - time <= HOUR_S);
  if (inHour.length < 2) return null;

  const values = inHour.map(([, value]) => value);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = Math.max(MIN_SPAN, high - low);
  const top = (low + high + span) / 2;

  const paths: string[] = [];
  let previous = -Infinity;
  for (const [time, value] of inHour) {
    const position = `${round(100 - ((end - time) / HOUR_S) * 100)} ${round(((top - value) / span) * 100)}`;
    // "h0" shows a single reading as a dot
    if (time - previous > MAX_GAP_S) paths.push(`M${position}h0`);
    else paths[paths.length - 1] += `L${position}`;
    previous = time;
  }
  return { paths, low, high };
}
