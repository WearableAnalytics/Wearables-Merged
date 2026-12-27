import { ArrowDownRight, ArrowUpRight, Minus } from 'lucide-react';
import { getSourceColor } from '../metricRegistry';
import type { SourceInfo } from '../types';
import { formatNum, type ActiveTab, type MetricGroup } from '../charts/dashboardFormatters';
import { summarizeGroup } from '../charts/metricCharts';

type DashboardKpiGridProps = {
  kpiGroups: MetricGroup[];
  sourceMap: Map<string, SourceInfo>;
  onSelectTab: (tab: ActiveTab) => void;
};

export function DashboardKpiGrid({
  kpiGroups,
  sourceMap,
  onSelectTab,
}: DashboardKpiGridProps) {
  if (kpiGroups.length === 0) return null;
  return (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
                  {kpiGroups.map((group) => {
                    const summary = summarizeGroup(group);
                    if (!summary) return null;
                    const dec = group.config.decimals ?? 0;
                    const valueText =
                      group.config.chartKind === 'blood_pressure' &&
                        summary.secondaryLatest !== undefined
                        ? `${formatNum(summary.primaryValue, 0)}/${formatNum(summary.secondaryLatest, 0)}`
                        : formatNum(summary.primaryValue, dec);
                    const delta = summary.delta;
                    const isNeutral = delta === undefined || Math.abs(delta) < 0.05;

                    return (
                      <button
                        key={group.config.metric}
                        type="button"
                        onClick={() => onSelectTab(group.config.category)}
                        className="surface-card p-3.5 text-left transition-colors hover:border-primary/40 flex flex-col gap-1"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate text-xs font-medium text-muted-foreground">
                            {group.config.shortLabel}
                          </span>
                          <div className="flex items-center gap-1">
                            {group.series.map((s) => (
                              <span
                                key={s.sourceId}
                                title={sourceMap.get(s.sourceId)?.label ?? s.sourceId}
                                className="inline-block h-2 w-2 rounded-full"
                                style={{
                                  backgroundColor: getSourceColor(
                                    s.sourceId,
                                    sourceMap.get(s.sourceId)?.color,
                                  ),
                                }}
                              />
                            ))}
                          </div>
                        </div>
                        <div className="flex items-baseline gap-1">
                          <span className="text-xl font-bold tracking-tight text-foreground">
                            {valueText}
                          </span>
                          {group.config.unit ? (
                            <span className="text-xs text-muted-foreground">
                              {group.config.unit}
                            </span>
                          ) : null}
                        </div>
                        <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
                          {isNeutral ? (
                            <>
                              <Minus className="h-3 w-3" />
                              <span>on baseline</span>
                            </>
                          ) : (
                            <>
                              {delta > 0 ? (
                                <ArrowUpRight className="h-3 w-3 text-emerald-600 dark:text-emerald-400" />
                              ) : (
                                <ArrowDownRight className="h-3 w-3 text-amber-600 dark:text-amber-400" />
                              )}
                              <span>
                                {delta > 0 ? '+' : ''}
                                {formatNum(delta, dec)} vs. 14d
                              </span>
                            </>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
  );
}
