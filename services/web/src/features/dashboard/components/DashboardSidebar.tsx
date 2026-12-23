import { useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import {
  AlertTriangle,
  Check,
  ExternalLink,
  Layers,
  Pencil,
  QrCode,
  UserRound,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { getSourceColor } from '../metricRegistry';
import type { SourceInfo } from '../types';
import { formatRelativeSync } from '../charts/dashboardFormatters';
import type { PatientSidebarMeta } from '../PatientDashboard';

type DashboardSidebarProps = {
  meta: PatientSidebarMeta;
  patientAge: number | null;
  activeMetricCount: number;
  onSaveNotes?: (notes: string) => void;
  onOpenCaseModal: () => void;
  resolvedGrafanaUrl?: string | null;
  sources: SourceInfo[];
  sourceMap: Map<string, SourceInfo>;
  hasMultipleSources: boolean;
  hasOverlappingMetrics: boolean;
  isSourceFiltered: boolean;
  effectiveSourceIds: string[];
  effectiveSourceSet: Set<string>;
  onSelectSourceIds: Dispatch<SetStateAction<string[]>>;
  compareSources: boolean;
  onToggleCompareSources: () => void;
  sidebarFooter?: ReactNode;
};

export function DashboardSidebar({
  meta,
  patientAge,
  activeMetricCount,
  onSaveNotes,
  onOpenCaseModal,
  resolvedGrafanaUrl,
  sources,
  sourceMap,
  hasMultipleSources,
  hasOverlappingMetrics,
  isSourceFiltered,
  effectiveSourceIds,
  effectiveSourceSet,
  onSelectSourceIds,
  compareSources,
  onToggleCompareSources,
  sidebarFooter,
}: DashboardSidebarProps) {
  const [editingNotes, setEditingNotes] = useState<boolean>(false);
  const [notesDraft, setNotesDraft] = useState<string>('');

  return (
    <aside className="space-y-4 lg:sticky lg:top-24">
          <div className="surface-card p-4 space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-primary/15 text-primary">
                  <UserRound className="h-4 w-4" />
                </div>
                <div className="min-w-0">
                  <h2 className="truncate text-sm font-semibold text-foreground">
                    {meta.firstName} {meta.lastName}
                  </h2>
                  <p className="truncate text-xs text-muted-foreground">
                    {meta.birthDate}
                    {patientAge !== null ? ` (${patientAge} yrs)` : ''}
                  </p>
                </div>
              </div>
              <span className="shrink-0 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium capitalize text-emerald-600 dark:text-emerald-400">
                {meta.status}
              </span>
            </div>

            <dl className="space-y-1.5 border-t border-border/60 pt-3 text-xs">
              {meta.studyArm ? (
                <div className="flex justify-between gap-2">
                  <dt className="text-muted-foreground">Study</dt>
                  <dd className="font-medium text-foreground">{meta.studyArm}</dd>
                </div>
              ) : null}
              {meta.enrolledSince ? (
                <div className="flex justify-between gap-2">
                  <dt className="text-muted-foreground">Enrolled</dt>
                  <dd className="font-medium text-foreground">{meta.enrolledSince}</dd>
                </div>
              ) : null}
              <div className="flex justify-between gap-2">
                <dt className="text-muted-foreground">Metrics</dt>
                <dd className="font-medium text-foreground">{activeMetricCount} active</dd>
              </div>
            </dl>

            {meta.notes || onSaveNotes ? (
              <div className="border-t border-border/60 pt-2.5 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[10px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Notes
                  </span>
                  {onSaveNotes && !editingNotes ? (
                    <button
                      type="button"
                      onClick={() => {
                        setNotesDraft(meta.notes ?? '');
                        setEditingNotes(true);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground print:hidden"
                      title="Edit notes"
                    >
                      <Pencil className="h-3 w-3" />
                      {meta.notes ? 'Edit' : 'Add'}
                    </button>
                  ) : null}
                </div>
                {editingNotes ? (
                  <div className="space-y-1.5 print:hidden">
                    <textarea
                      rows={3}
                      value={notesDraft}
                      onChange={(e) => setNotesDraft(e.target.value)}
                      placeholder="Add clinical note..."
                      className="w-full resize-none rounded-md border border-border bg-background px-2 py-1.5 text-xs text-foreground outline-none focus:ring-1 focus:ring-primary/50"
                    />
                    <div className="flex justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setEditingNotes(false)}
                        className="rounded-md px-2 py-1 text-[11px] text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          onSaveNotes?.(notesDraft.trim());
                          setEditingNotes(false);
                        }}
                        className="rounded-md bg-primary px-2.5 py-1 text-[11px] font-medium text-primary-foreground hover:opacity-90"
                      >
                        Save
                      </button>
                    </div>
                  </div>
                ) : meta.notes ? (
                  <p className="text-xs text-muted-foreground leading-relaxed whitespace-pre-wrap">
                    {meta.notes}
                  </p>
                ) : (
                  <p className="text-xs italic text-muted-foreground/70">No notes yet</p>
                )}
              </div>
            ) : null}

            <div className="space-y-1.5 print:hidden">
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="w-full h-8 text-xs"
                onClick={() => onOpenCaseModal()}
              >
                <QrCode className="mr-1.5 h-3.5 w-3.5" />
                Case Data & QR
              </Button>
              {resolvedGrafanaUrl ? (
                <a
                  href={resolvedGrafanaUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-8 w-full items-center justify-center rounded-md border border-border bg-transparent px-3 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
                >
                  <ExternalLink className="mr-1.5 h-3.5 w-3.5" />
                  Open in Grafana
                </a>
              ) : null}
            </div>
          </div>

          <div className="surface-card p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                Data Sources
              </span>
              {hasMultipleSources && isSourceFiltered ? (
                <button
                  type="button"
                  onClick={() => onSelectSourceIds([])}
                  className="text-[11px] font-medium text-primary hover:underline"
                >
                  Show all
                </button>
              ) : null}
            </div>

            <div className="space-y-1">
              {sources.map((src) => {
                const color = getSourceColor(src.id, src.color);
                const isSelected = isSourceFiltered && effectiveSourceSet.has(src.id);
                const isDimmed = isSourceFiltered && !isSelected;
                return (
                  <button
                    key={src.id}
                    type="button"
                    disabled={!hasMultipleSources}
                    onClick={() =>
                      onSelectSourceIds((prev) => {
                        const valid = prev.filter((id) => sourceMap.has(id));
                        const next = valid.includes(src.id)
                          ? valid.filter((id) => id !== src.id)
                          : [...valid, src.id];
                        return next.length === 0 || next.length >= sources.length ? [] : next;
                      })
                    }
                    className={`w-full rounded-lg px-2.5 py-2 text-left transition-colors ${isSelected
                      ? 'bg-primary/12 ring-1 ring-primary/40'
                      : hasMultipleSources
                        ? 'hover:bg-muted/60'
                        : ''
                      } ${isDimmed ? 'opacity-50' : ''}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className="h-2.5 w-2.5 shrink-0 rounded-full"
                          style={{ backgroundColor: color }}
                        />
                        <span className="truncate text-xs font-medium text-foreground">
                          {src.label}
                        </span>
                      </div>
                      {isSelected ? (
                        <Check className="h-3.5 w-3.5 shrink-0 text-primary" />
                      ) : (
                        <span className="shrink-0 text-[11px] text-muted-foreground">
                          {formatRelativeSync(src.lastSyncedAt)}
                        </span>
                      )}
                    </div>
                    {src.authStatus === 'reauth_required' ? (
                      <div
                        title={
                          src.authError
                            ? `Patient needs to reconnect ${src.label} in the mobile app (${src.authError})`
                            : `Patient needs to reconnect ${src.label} in the mobile app`
                        }
                        className="mt-1 pl-4 flex items-center gap-1 text-[11px] font-medium text-amber-500"
                      >
                        <AlertTriangle className="h-3 w-3 shrink-0" />
                        <span>Reconnect needed</span>
                      </div>
                    ) : null}
                    {src.deviceHint ? (
                      <p
                        title={src.deviceHint.replace(/\n/g, ' · ')}
                        className="mt-0.5 pl-4 text-[11px] leading-snug text-muted-foreground whitespace-pre-line line-clamp-2"
                      >
                        {src.deviceHint}
                      </p>
                    ) : null}
                  </button>
                );
              })}
            </div>

            {hasMultipleSources &&
              hasOverlappingMetrics &&
              (!isSourceFiltered || effectiveSourceIds.length > 1) ? (
              <div className="border-t border-border/60 pt-2.5 print:hidden">
                <button
                  type="button"
                  onClick={() => onToggleCompareSources()}
                  className="flex w-full items-center justify-between rounded-lg border border-border px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                >
                  <span className="flex items-center gap-1.5">
                    <Layers className="h-3.5 w-3.5" />
                    Overlap view
                  </span>
                  <span className="font-medium text-foreground">
                    {compareSources ? 'Compare' : 'Combined'}
                  </span>
                </button>
              </div>
            ) : null}
          </div>

          {sidebarFooter ? <div className="print:hidden">{sidebarFooter}</div> : null}
        </aside>
  );
}
