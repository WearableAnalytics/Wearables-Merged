interface TopProgressBarProps {
  active: boolean;
  /** Optional percentage from 0 to 100. When omitted, displays an indeterminate bar. */
  progress?: number;
}

/**
 * Fixed top-of-viewport horizontal loading indicator (nprogress-style)
 * that never shifts page layout.
 */
export function TopProgressBar({ active, progress }: TopProgressBarProps) {
  if (!active) {
    return null;
  }

  const clampedProgress =
    typeof progress === 'number' && Number.isFinite(progress)
      ? Math.max(5, Math.min(100, Math.round(progress)))
      : undefined;

  return (
    <div
      role="progressbar"
      aria-label="Loading wearable data"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={clampedProgress}
      className="pointer-events-none fixed inset-x-0 top-0 z-[60] h-0.5 overflow-hidden bg-primary/15"
    >
      {clampedProgress !== undefined ? (
        <div
          className="h-full bg-primary transition-all duration-300 ease-out"
          style={{ width: `${clampedProgress}%` }}
        />
      ) : (
        <div className="h-full w-1/3 animate-pulse bg-primary" />
      )}
    </div>
  );
}
