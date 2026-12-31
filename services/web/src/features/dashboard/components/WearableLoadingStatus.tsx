import { Loader2 } from 'lucide-react';

type WearableLoadingStatusProps = {
  active: boolean;
  loadedChunks?: number;
  totalChunks?: number;
};

/**
 * Fixed bottom-right loading indicator for background wearable data fetches, above the analysis button
 */
export function WearableLoadingStatus({
  active,
  loadedChunks,
  totalChunks,
}: WearableLoadingStatusProps) {
  if (!active) {
    return null;
  }

  const hasChunkProgress =
    typeof loadedChunks === 'number' && typeof totalChunks === 'number' && totalChunks > 1;
  const progressPct = hasChunkProgress
    ? Math.max(6, Math.min(100, Math.round((loadedChunks / totalChunks) * 100)))
    : null;

  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-none fixed bottom-28 right-5 z-40 w-72 rounded-xl border border-border/80 bg-card/95 px-3.5 py-2.5 text-xs text-muted-foreground shadow-lg backdrop-blur-md"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Loader2
            aria-hidden="true"
            className="h-3.5 w-3.5 shrink-0 animate-spin text-sky-500 dark:text-sky-400 motion-reduce:animate-none"
          />
          <span className="truncate font-medium text-foreground">
            {hasChunkProgress
              ? `Loading older wearable data (${loadedChunks}/${totalChunks})...`
              : 'Loading wearable data...'}
          </span>
        </div>
        {progressPct !== null ? (
          <span className="shrink-0 tabular-nums text-[11px] text-muted-foreground">
            {progressPct}%
          </span>
        ) : null}
      </div>
      <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-muted">
        {progressPct !== null ? (
          <div
            className="h-full rounded-full bg-sky-500 dark:bg-sky-400 transition-[width] duration-200 ease-out"
            style={{ width: `${progressPct}%` }}
          />
        ) : (
          <div className="h-full w-2/5 rounded-full bg-sky-500 dark:bg-sky-400 animate-loading-indeterminate" />
        )}
      </div>
    </div>
  );
}
