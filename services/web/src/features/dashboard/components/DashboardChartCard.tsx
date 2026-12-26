import type { Dispatch, SetStateAction } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { EChartBox } from './EChartBox';
import { WorkoutTimelineCard } from './WorkoutTimelineCard';
import { CATEGORY_LABELS, getSourceColor } from '../metricRegistry';
import type { MetricSeries, SleepStage, SourceInfo } from '../types';
import {
  SLEEP_STAGE_META,
  formatMinutes,
  formatNum,
  type ActiveTab,
  type CumulativeViewMode,
  type MetricGroup,
  type SleepDurationViewMode,
  type SleepSegmentViewMode,
  type WorkoutMarkerRange,
} from '../charts/dashboardFormatters';
import {
  buildSleepNightlyBarOption,
  buildSleepScheduleOption,
  buildSleepSingleNightDonutOption,
  buildSleepStagesStackedOption,
  computeSleepBlocks,
  pickBestSleepSeries,
  renderSingleNightScheduleView,
  splitSleepSessions,
  type SleepStageSourceEntry,
} from '../charts/sleepCharts';
import {
  buildChartOption,
  buildCumulativeBarOption,
  renderSingleReadingView,
} from '../charts/metricCharts';

export type FocusedWorkoutRef = {
  startMs: number;
  endMs?: number;
  sourceId?: string;
  label?: string;
  nonce: number;
};

type DashboardChartCardProps = {
  group: MetricGroup;
  allSeries: MetricSeries[];
  sourceMap: Map<string, SourceInfo>;
  compareSources: boolean;
  isDark: boolean;
  patientAge: number | null;
  activeTimeWindow: [number, number];
  showZoomControls: boolean;
  showWorkoutMarkers: boolean;
  workoutOverlayRanges: WorkoutMarkerRange[];
  selectedSleepNightIdx: number | null;
  onSelectSleepNightIdx: (idx: number | null) => void;
  sleepDurationView: SleepDurationViewMode;
  onChangeSleepDurationView: (mode: SleepDurationViewMode) => void;
  sleepSegmentView: SleepSegmentViewMode;
  onChangeSleepSegmentView: (mode: SleepSegmentViewMode) => void;
  sleepStageSourceEntries: SleepStageSourceEntry[];
  activeSleepStageEntry: SleepStageSourceEntry | null;
  onSelectSleepStageSourceId: (id: string | null) => void;
  cumulativeViewMode: CumulativeViewMode;
  onChangeCumulativeViewMode: (mode: CumulativeViewMode) => void;
  focusedWorkout: FocusedWorkoutRef | null;
  onFocusWorkout: Dispatch<SetStateAction<FocusedWorkoutRef | null>>;
  onSelectTab: (tab: ActiveTab) => void;
  onZoomRangeChange?: (range: [number, number] | null) => void;
};

export function DashboardChartCard({
  group,
  allSeries,
  sourceMap,
  compareSources,
  isDark,
  patientAge,
  activeTimeWindow,
  showZoomControls,
  showWorkoutMarkers,
  workoutOverlayRanges,
  selectedSleepNightIdx,
  onSelectSleepNightIdx,
  sleepDurationView,
  onChangeSleepDurationView,
  sleepSegmentView,
  onChangeSleepSegmentView,
  sleepStageSourceEntries,
  activeSleepStageEntry,
  onSelectSleepStageSourceId,
  cumulativeViewMode,
  onChangeCumulativeViewMode,
  focusedWorkout,
  onFocusWorkout,
  onSelectTab,
  onZoomRangeChange,
}: DashboardChartCardProps) {
    const isHypnogram = group.config.chartKind === 'hypnogram';
    const isWorkoutTimeline = group.config.chartKind === 'workout_timeline';
    const isWide = isHypnogram || isWorkoutTimeline;
    const bestSleepSeries = isHypnogram ? pickBestSleepSeries(group.series) : null;
    const sleepSessions = bestSleepSeries ? splitSleepSessions(bestSleepSeries) : [];
    const activeSleepIdx =
      sleepSessions.length > 0
        ? Math.min(
          sleepSessions.length - 1,
          Math.max(0, selectedSleepNightIdx ?? sleepSessions.length - 1),
        )
        : 0;
    const activeSleepSeries = sleepSessions[activeSleepIdx] ?? bestSleepSeries;
    const effectiveGroup: MetricGroup =
      isHypnogram && activeSleepSeries ? { ...group, series: [activeSleepSeries] } : group;

    const hasSleepDurationModes =
      group.config.metric === 'SLEEP_DURATION' && activeSleepStageEntry !== null;
    const isSingleNightSleepStages =
      hasSleepDurationModes &&
      sleepDurationView === 'stages' &&
      activeSleepStageEntry !== null &&
      activeSleepStageEntry.nights.length === 1;
    const singleNightSummary = isSingleNightSleepStages
      ? activeSleepStageEntry.nights[0]
      : null;
    const scheduleEntries = compareSources
      ? sleepStageSourceEntries
      : activeSleepStageEntry
        ? [activeSleepStageEntry]
        : [];
    const scheduleUniqueNightCount = new Set(
      scheduleEntries.flatMap((e) => e.nights.map((n) => n.label)),
    ).size;
    const isSingleNightSleepSchedule =
      hasSleepDurationModes &&
      sleepDurationView === 'schedule' &&
      scheduleUniqueNightCount === 1;
    const isCategorySleepDuration = hasSleepDurationModes && sleepDurationView !== 'total';
    const isCumulativeBarMetric =
      group.config.kpiMode === 'daily_sum' && group.config.chartKind === 'bar';

    const totalPointsInGroup = group.series.reduce((sum, s) => sum + s.points.length, 0);
    const isSingleReadingGroup =
      !isHypnogram &&
      !isWorkoutTimeline &&
      !isCategorySleepDuration &&
      totalPointsInGroup >= 1 &&
      group.series.every((s) => s.points.length <= 1);

    const windowSpanHours = (activeTimeWindow[1] - activeTimeWindow[0]) / 3_600_000;
    const requestedCumulativeMode: 'daily' | 'hourly' =
      cumulativeViewMode === 'auto'
        ? windowSpanHours <= 36
          ? 'hourly'
          : 'daily'
        : cumulativeViewMode;
    const cumulativeResult =
      isCumulativeBarMetric && !isSingleReadingGroup
        ? buildCumulativeBarOption(
          effectiveGroup,
          sourceMap,
          compareSources,
          isDark,
          requestedCumulativeMode,
        )
        : null;

    const nightlySleepResult =
      group.config.metric === 'SLEEP_DURATION' &&
        !hasSleepDurationModes &&
        !isSingleReadingGroup
        ? buildSleepNightlyBarOption(effectiveGroup, sourceMap, compareSources, isDark)
        : null;
    const isNightlySleepBarActive =
      nightlySleepResult !== null &&
      (!nightlySleepResult.hasRawSegments || sleepSegmentView === 'nightly');

    const option =
      isSingleNightSleepStages && singleNightSummary
        ? buildSleepSingleNightDonutOption(singleNightSummary, isDark)
        : hasSleepDurationModes && sleepDurationView === 'stages' && activeSleepStageEntry
          ? buildSleepStagesStackedOption(
            activeSleepStageEntry.nights,
            isDark,
            group.config.referenceBand,
          )
          : hasSleepDurationModes && sleepDurationView === 'schedule'
            ? buildSleepScheduleOption(scheduleEntries, isDark)
            : isNightlySleepBarActive && nightlySleepResult
              ? nightlySleepResult.option
              : cumulativeResult
                ? cumulativeResult.option
                : buildChartOption(
                  effectiveGroup,
                  sourceMap,
                  compareSources,
                  isDark,
                  activeTimeWindow,
                  showWorkoutMarkers ? workoutOverlayRanges : undefined,
                );
    const sleepSummary = activeSleepSeries ? computeSleepBlocks(activeSleepSeries) : null;
    const sleepNightMeta = (() => {
      if (!sleepSummary || sleepSummary.blocks.length === 0) return null;
      const startDt = new Date(sleepSummary.blocks[0].startMs);
      const endDt = new Date(sleepSummary.blocks[sleepSummary.blocks.length - 1].endMs);
      const fmtDate = (d: Date) =>
        d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
      const fmtTime = (d: Date) =>
        d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', hour12: false });
      const sameDay =
        startDt.getFullYear() === endDt.getFullYear() &&
        startDt.getMonth() === endDt.getMonth() &&
        startDt.getDate() === endDt.getDate();
      const rangeStr = sameDay
        ? `${fmtDate(startDt)} ${fmtTime(startDt)}-${fmtTime(endDt)}`
        : `${fmtDate(startDt)} ${fmtTime(startDt)} - ${fmtDate(endDt)} ${fmtTime(endDt)}`;
      const srcInfo = activeSleepSeries
        ? {
          label: sourceMap.get(activeSleepSeries.sourceId)?.label ?? activeSleepSeries.sourceId,
          color: getSourceColor(
            activeSleepSeries.sourceId,
            sourceMap.get(activeSleepSeries.sourceId)?.color,
          ),
        }
        : null;
      return { rangeStr, source: srcInfo };
    })();
    const cardTitle =
      isHypnogram && sleepSessions.length > 1 ? 'Sleep Stages' : group.config.label;

    return (
      <div
        className={`surface-card p-4 ${isWide ? 'xl:col-span-2' : ''}`}
      >
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">{cardTitle}</h3>
            {!sleepSummary && !isWorkoutTimeline && group.config.unit ? (
              <span className="rounded bg-muted/60 px-1.5 py-0.5 text-[11px] font-normal text-muted-foreground">
                {group.config.unit}
              </span>
            ) : null}
            {hasSleepDurationModes ? (
              <>
                <div className="inline-flex items-center rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                  {(
                    [
                      { id: 'stages', label: 'Stages' },
                      { id: 'schedule', label: 'Schedule' },
                      { id: 'total', label: 'Total' },
                    ] as const
                  ).map((mode) => (
                    <button
                      key={mode.id}
                      type="button"
                      onClick={() => onChangeSleepDurationView(mode.id)}
                      className={`rounded px-2 py-0.5 font-medium transition-colors ${sleepDurationView === mode.id
                        ? 'bg-primary text-primary-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      {mode.label}
                    </button>
                  ))}
                </div>
                {sleepStageSourceEntries.length > 1 &&
                  (sleepDurationView === 'stages' ||
                    (sleepDurationView === 'schedule' && !compareSources)) ? (
                  <div className="inline-flex items-center gap-0.5 rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                    {sleepStageSourceEntries.map((entry) => {
                      const active = activeSleepStageEntry?.sourceId === entry.sourceId;
                      return (
                        <button
                          key={entry.sourceId}
                          type="button"
                          onClick={() => onSelectSleepStageSourceId(entry.sourceId)}
                          className={`inline-flex items-center gap-1 rounded px-2 py-0.5 font-medium transition-colors ${active
                            ? 'bg-muted text-foreground'
                            : 'text-muted-foreground hover:text-foreground'
                            }`}
                        >
                          <span
                            className="h-2 w-2 rounded-full"
                            style={{ backgroundColor: entry.color }}
                          />
                          {entry.label}
                        </button>
                      );
                    })}
                  </div>
                ) : null}
              </>
            ) : null}
            {nightlySleepResult && nightlySleepResult.hasRawSegments ? (
              <div className="inline-flex items-center rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                {(
                  [
                    { id: 'nightly', label: 'Nightly' },
                    { id: 'segments', label: 'Segments' },
                  ] as const
                ).map((mode) => (
                  <button
                    key={mode.id}
                    type="button"
                    onClick={() => onChangeSleepSegmentView(mode.id)}
                    className={`rounded px-2 py-0.5 font-medium transition-colors ${sleepSegmentView === mode.id
                      ? 'bg-primary text-primary-foreground'
                      : 'text-muted-foreground hover:text-foreground'
                      }`}
                  >
                    {mode.label}
                  </button>
                ))}
              </div>
            ) : null}
            {cumulativeResult && cumulativeResult.hasAnyIntraday ? (
              <>
                <div className="inline-flex items-center rounded-md border border-border bg-muted/30 p-0.5 text-[11px]">
                  {(
                    [
                      { id: 'daily', label: 'Daily' },
                      { id: 'hourly', label: 'Hourly' },
                    ] as const
                  ).map((mode) => (
                    <button
                      key={mode.id}
                      type="button"
                      onClick={() => onChangeCumulativeViewMode(mode.id)}
                      className={`rounded px-2 py-0.5 font-medium transition-colors ${cumulativeResult.effectiveMode === mode.id
                        ? 'bg-primary text-primary-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      {mode.label}
                    </button>
                  ))}
                </div>
                {cumulativeResult.dailyOnlyBadges.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                    {cumulativeResult.dailyOnlyBadges.map((badge) => (
                      <span
                        key={badge.sourceId}
                        title="Daily total only (provider does not expose hourly values)"
                        className="inline-flex items-center gap-1 rounded-md border border-border bg-muted/30 px-2 py-0.5"
                      >
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: badge.color }}
                        />
                        <span className="font-medium text-foreground">{badge.label}:</span>
                        <span className="tabular-nums">
                          {formatNum(badge.total, group.config.decimals ?? 0)}/d
                        </span>
                      </span>
                    ))}
                  </div>
                ) : null}
              </>
            ) : null}
            {isWide && sleepSessions.length > 1 ? (
              <div className="inline-flex items-center gap-1 rounded-md border border-border bg-muted/30 px-1 py-0.5 text-[11px] text-muted-foreground">
                <button
                  type="button"
                  disabled={activeSleepIdx <= 0}
                  onClick={() => onSelectSleepNightIdx(Math.max(0, activeSleepIdx - 1))}
                  title="Previous night"
                  className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                >
                  <ChevronLeft className="h-3 w-3" />
                </button>
                <span className="inline-flex items-center gap-1.5 px-1 font-medium text-foreground">
                  <span>{sleepNightMeta?.rangeStr}</span>
                  {sleepNightMeta?.source ? (
                    <>
                      <span className="h-2.5 w-px bg-border" />
                      <span className="inline-flex items-center gap-1 font-normal text-muted-foreground">
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: sleepNightMeta.source.color }}
                        />
                        <span>{sleepNightMeta.source.label}</span>
                      </span>
                    </>
                  ) : null}
                </span>
                <span className="text-[10px] opacity-70">
                  ({activeSleepIdx + 1}/{sleepSessions.length})
                </span>
                <button
                  type="button"
                  disabled={activeSleepIdx >= sleepSessions.length - 1}
                  onClick={() =>
                    onSelectSleepNightIdx(
                      Math.min(sleepSessions.length - 1, activeSleepIdx + 1),
                    )
                  }
                  title="Next night"
                  className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                >
                  <ChevronRight className="h-3 w-3" />
                </button>
              </div>
            ) : sleepNightMeta ? (
              <span className="inline-flex items-center gap-2 text-xs font-normal text-muted-foreground">
                <span>{sleepNightMeta.rangeStr}</span>
                {sleepNightMeta.source ? (
                  <>
                    <span className="h-2.5 w-px bg-border" />
                    <span className="inline-flex items-center gap-1.5">
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{ backgroundColor: sleepNightMeta.source.color }}
                      />
                      <span>{sleepNightMeta.source.label}</span>
                    </span>
                  </>
                ) : null}
              </span>
            ) : null}
          </div>
          {sleepSummary ? (
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground">
              {(['deep', 'light', 'rem', 'awake'] as SleepStage[]).map((st) => (
                <span key={st} className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2.5 w-2.5 rounded-sm"
                    style={{ backgroundColor: SLEEP_STAGE_META[st].color }}
                  />
                  <span className="font-medium text-foreground">{SLEEP_STAGE_META[st].label}</span>
                  <span>{formatMinutes(sleepSummary.totals[st])}</span>
                </span>
              ))}
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground">
              {group.config.referenceBand ? (
                <span>
                  Ref {group.config.referenceBand[0]}-{group.config.referenceBand[1]}
                  {group.config.ageAdjustedReference && patientAge !== null
                    ? ` (age ${patientAge})`
                    : ''}
                </span>
              ) : !group.config.unit ? (
                <span>{CATEGORY_LABELS[group.config.category]}</span>
              ) : null}
            </div>
          )}
        </div>
        {isSingleNightSleepStages && singleNightSummary ? (
          <div className="grid grid-cols-1 items-center gap-4 sm:grid-cols-[190px_1fr]">
            <EChartBox option={option} height={210} isDark={isDark} showZoomControls={false} />
            <div className="space-y-2.5 text-xs">
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border/60 pb-2">
                <div>
                  <div className="font-semibold text-foreground">{singleNightSummary.label}</div>
                  <div className="text-[11px] text-muted-foreground">
                    {new Date(singleNightSummary.startMs).toLocaleTimeString('en-GB', {
                      hour: '2-digit',
                      minute: '2-digit',
                      hour12: false,
                    })}{' '}
                    -{' '}
                    {new Date(singleNightSummary.endMs).toLocaleTimeString('en-GB', {
                      hour: '2-digit',
                      minute: '2-digit',
                      hour12: false,
                    })}
                  </div>
                </div>
                <div className="text-right">
                  <div className="font-semibold text-foreground">
                    {singleNightSummary.totalBedMins > 0
                      ? `${Math.round((singleNightSummary.asleepMins / singleNightSummary.totalBedMins) * 100)}% efficiency`
                      : ''}
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    In bed: {formatMinutes(singleNightSummary.totalBedMins)}
                  </div>
                </div>
              </div>
              <div className="space-y-1.5">
                {(['deep', 'light', 'rem', 'awake'] as SleepStage[]).map((st) => {
                  const mins = singleNightSummary.totals[st];
                  const pct =
                    singleNightSummary.totalBedMins > 0
                      ? Math.round((mins / singleNightSummary.totalBedMins) * 100)
                      : 0;
                  return (
                    <div key={st} className="flex items-center justify-between gap-3">
                      <span className="inline-flex items-center gap-2 text-muted-foreground">
                        <span
                          className="h-2.5 w-2.5 rounded-sm"
                          style={{ backgroundColor: SLEEP_STAGE_META[st].color }}
                        />
                        <span className="font-medium text-foreground">
                          {SLEEP_STAGE_META[st].label}
                        </span>
                      </span>
                      <span className="tabular-nums text-foreground">
                        <strong>{formatMinutes(mins)}</strong>{' '}
                        <span className="text-muted-foreground">({pct}%)</span>
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        ) : isWorkoutTimeline ? (
          <WorkoutTimelineCard
            workoutSeries={effectiveGroup.series}
            allSeries={allSeries}
            sourceMap={sourceMap}
            isDark={isDark}
            onInspectRange={onZoomRangeChange}
            focusedWorkout={focusedWorkout}
          />
        ) : isSingleNightSleepSchedule ? (
          renderSingleNightScheduleView(scheduleEntries)
        ) : isSingleReadingGroup ? (
          renderSingleReadingView(effectiveGroup, sourceMap)
        ) : (
          <EChartBox
            option={option}
            height={isWide ? 220 : 250}
            group={
              group.config.chartKind === 'hypnogram' ||
                isCategorySleepDuration ||
                isNightlySleepBarActive ||
                cumulativeResult !== null
                ? undefined
                : 'patient-dashboard'
            }
            isDark={isDark}
            showZoomControls={showZoomControls}
            onZoomRangeChange={
              group.config.chartKind === 'hypnogram' ||
                isCategorySleepDuration ||
                isNightlySleepBarActive ||
                cumulativeResult !== null
                ? undefined
                : onZoomRangeChange
            }
            onSeriesClick={
              group.config.chartKind === 'line'
                ? (params) => {
                  if (params.seriesName === '__workout_markers__' && Array.isArray(params.value)) {
                    const startMs = Number(params.value[0]);
                    const markerIdx = Number(params.value[2]);
                    const marker = Number.isFinite(markerIdx)
                      ? workoutOverlayRanges[markerIdx]
                      : undefined;
                    if (Number.isFinite(startMs)) {
                      const rawEndMs = Number(params.value[1]);
                      onFocusWorkout((prev) => ({
                        startMs,
                        endMs: marker?.endMs ?? (Number.isFinite(rawEndMs) ? rawEndMs : undefined),
                        sourceId: marker?.preferredSourceId,
                        label: marker?.label,
                        nonce: (prev?.nonce ?? 0) + 1,
                      }));
                      onSelectTab('activity');
                    }
                  }
                }
                : undefined
            }
          />
        )}
      </div>
    );
}
