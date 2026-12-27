import type { SourceInfo } from '../types';
import { formatNum, type ActiveTab, type MetricGroup } from '../charts/dashboardFormatters';
import { summarizeGroup } from '../charts/metricCharts';

type DashboardSummaryTableProps = {
  groups: MetricGroup[];
  compact?: boolean;
  rangeLabel: string;
  sourceMap: Map<string, SourceInfo>;
  onSelectTab: (tab: ActiveTab) => void;
};

export function DashboardSummaryTable({
  groups,
  compact = false,
  rangeLabel,
  sourceMap,
  onSelectTab,
}: DashboardSummaryTableProps) {
    const rows = groups.filter((g) => g.config.chartKind !== 'hypnogram');
    if (rows.length === 0) return null;
    return (
      <div className="surface-card overflow-hidden p-4">
        <div className="mb-2.5 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-foreground">
            {compact ? `Summary (${rangeLabel})` : `All Metrics - Clinical Summary (${rangeLabel})`}
          </h3>
          {compact ? (
            <button
              type="button"
              onClick={() => onSelectTab('table')}
              className="text-xs font-medium text-primary hover:underline print:hidden"
            >
              Full table →
            </button>
          ) : null}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-border text-muted-foreground">
                <th className="py-2 pr-4 font-medium">Metric</th>
                <th className="py-2 pr-4 font-medium">Avg/Latest</th>
                <th className="py-2 pr-4 font-medium">Min-Max</th>
                <th className="py-2 pr-4 font-medium">14d Baseline</th>
                <th className="py-2 pr-4 font-medium">Source</th>
                {!compact ? <th className="py-2 text-right font-medium">Samples</th> : null}
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {rows.map((group) => {
                const summary = summarizeGroup(group);
                if (!summary) return null;
                const dec = group.config.decimals ?? 0;
                const unit = group.config.unit ? ` ${group.config.unit}` : '';
                const valueText =
                  group.config.chartKind === 'blood_pressure' &&
                    summary.secondaryLatest !== undefined
                    ? `${formatNum(summary.primaryValue, 0)}/${formatNum(summary.secondaryLatest, 0)}`
                    : formatNum(summary.primaryValue, dec);
                return (
                  <tr key={group.config.metric} className="text-foreground">
                    <td className="py-2 pr-4 font-medium">
                      <button
                        type="button"
                        onClick={() => onSelectTab(group.config.category)}
                        className="text-left hover:text-primary hover:underline"
                      >
                        {group.config.label}
                      </button>
                    </td>
                    <td className="py-2 pr-4 font-semibold">
                      {valueText}
                      {unit}
                    </td>
                    <td className="py-2 pr-4 text-muted-foreground">
                      {formatNum(summary.min, dec)}-{formatNum(summary.max, dec)}
                      {unit}
                    </td>
                    <td className="py-2 pr-4 text-muted-foreground">
                      {summary.baseline !== undefined
                        ? `${formatNum(summary.baseline, dec)}${unit}`
                        : '-'}
                    </td>
                    <td className="py-2 pr-4 text-muted-foreground">
                      {group.series
                        .map((s) => sourceMap.get(s.sourceId)?.label ?? s.sourceId)
                        .join(', ')}
                    </td>
                    {!compact ? (
                      <td className="py-2 text-right text-muted-foreground">{summary.count}</td>
                    ) : null}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    );
}
