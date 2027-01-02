import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useTheme } from '@/context/ThemeContext';
import { DashboardChartCard, type FocusedWorkoutRef } from './components/DashboardChartCard';
import { DashboardSummaryTable } from './components/DashboardSummaryTable';
import { DashboardSidebar } from './components/DashboardSidebar';
import { DashboardTopBar } from './components/DashboardTopBar';
import { DashboardKpiGrid } from './components/DashboardKpiGrid';
import { CaseQrModal } from './components/CaseQrModal';
import { loadSessionValue, saveSessionValue } from './dashboardSession';
import { CATEGORY_ORDER, getMetricConfig, getSourceColor } from './metricRegistry';
import type { DashboardPayload, MetricCategory, MetricSeries, SourceInfo } from './types';
import {
  computeAgeYears,
  loadSelectedSources,
  toDatetimeLocalInput,
  type ActiveTab,
  type CumulativeViewMode,
  type MetricGroup,
  type SleepDurationViewMode,
  type SleepSegmentViewMode,
  type WorkoutMarkerRange,
} from './charts/dashboardFormatters';
import {
  extractSleepNightSummaries,
  pickBestSleepSeries,
  type SleepStageSourceEntry,
} from './charts/sleepCharts';

export type PatientSidebarMeta = {
  patientId: string;
  firstName: string;
  lastName: string;
  birthDate: string;
  caseId: string;
  caseToken: string;
  status: 'active' | 'paused' | 'completed';
  studyArm?: string;
  enrolledSince?: string;
  notes?: string;
};

type PatientDashboardProps = {
  data: DashboardPayload;
  patientMeta?: PatientSidebarMeta;
  storageScope?: string;
  rangeDays: number;
  onRangeDaysChange?: (days: number) => void;
  customRange?: { start: Date; end: Date } | null;
  onCustomRangeChange?: (range: { start: Date; end: Date } | null) => void;
  onJumpToLatest?: () => void;
  jumpingToLatest?: boolean;
  liveMode?: boolean;
  onLiveModeChange?: (live: boolean) => void;
  onZoomRangeChange?: (range: [number, number] | null) => void;
  fullResolution?: boolean;
  onFullResolutionChange?: (full: boolean) => void;
  onRefresh?: () => void;
  onSaveNotes?: (notes: string) => void;
  grafanaUrl?: string;
  sidebarFooter?: ReactNode;
};


export function PatientDashboard({
  data,
  patientMeta,
  storageScope,
  rangeDays,
  onRangeDaysChange,
  customRange,
  onCustomRangeChange,
  onJumpToLatest,
  jumpingToLatest = false,
  liveMode = false,
  onLiveModeChange,
  onZoomRangeChange,
  fullResolution = false,
  onFullResolutionChange,
  onRefresh,
  onSaveNotes,
  grafanaUrl,
  sidebarFooter,
}: PatientDashboardProps) {
  const { isDark } = useTheme();
  const sourceStorageKey = storageScope
    ? `wearables.dashboard.case.${storageScope}.source`
    : 'wearables.dashboard.source';
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>(() =>
    loadSelectedSources(sourceStorageKey),
  );
  const [compareSources, setCompareSources] = useState<boolean>(() =>
    loadSessionValue<boolean>('wearables.dashboard.compareSources', true),
  );
  const [activeTab, setActiveTab] = useState<ActiveTab>(() =>
    loadSessionValue<ActiveTab>('wearables.dashboard.activeTab', 'overview'),
  );

  useEffect(() => {
    setSelectedSourceIds(loadSelectedSources(sourceStorageKey));
  }, [sourceStorageKey]);

  useEffect(() => {
    saveSessionValue(sourceStorageKey, selectedSourceIds);
  }, [sourceStorageKey, selectedSourceIds]);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.compareSources', compareSources);
  }, [compareSources]);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.activeTab', activeTab);
  }, [activeTab]);

  // Custom date range state (does not fetch until explicitly applied)
  const [customRangeOpen, setCustomRangeOpen] = useState<boolean>(Boolean(customRange));
  const [customFrom, setCustomFrom] = useState<string>(() =>
    toDatetimeLocalInput(
      customRange?.start ?? new Date(Date.now() - rangeDays * 86400_000),
    ),
  );
  const [customTo, setCustomTo] = useState<string>(() =>
    toDatetimeLocalInput(customRange?.end ?? new Date()),
  );
  const [customEndLive, setCustomEndLive] = useState<boolean>(false);
  const [selectedSleepNightIdx, setSelectedSleepNightIdx] = useState<number | null>(null);
  const [sleepDurationView, setSleepDurationView] = useState<SleepDurationViewMode>('stages');
  const [sleepSegmentView, setSleepSegmentView] = useState<SleepSegmentViewMode>('nightly');
  const [selectedSleepStageSourceId, setSelectedSleepStageSourceId] = useState<string | null>(null);
  const [cumulativeViewMode, setCumulativeViewMode] = useState<CumulativeViewMode>('auto');
  const [showZoomControls, setShowZoomControls] = useState<boolean>(false);
  const [showWorkoutMarkers, setShowWorkoutMarkers] = useState<boolean>(() =>
    loadSessionValue<boolean>('wearables.dashboard.showWorkoutMarkers', true),
  );
  const [focusedWorkout, setFocusedWorkout] = useState<FocusedWorkoutRef | null>(null);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.showWorkoutMarkers', showWorkoutMarkers);
  }, [showWorkoutMarkers]);

  useEffect(() => {
    if (!customRange) return;
    setCustomRangeOpen(true);
    setCustomEndLive(false);
    setCustomFrom(toDatetimeLocalInput(customRange.start));
    setCustomTo(toDatetimeLocalInput(customRange.end));
  }, [customRange]);

  const applyCustomRange = (fromStr = customFrom, toStr = customTo, live = customEndLive) => {
    const start = new Date(fromStr);
    const end = live ? new Date() : new Date(toStr);
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || start.getTime() >= end.getTime()) {
      return;
    }
    onCustomRangeChange?.({ start, end });
  };

  useEffect(() => {
    if (!customRangeOpen || !customEndLive) return;
    const tick = () => {
      const now = new Date();
      const nextTo = toDatetimeLocalInput(now);
      setCustomTo(nextTo);
      applyCustomRange(customFrom, nextTo, true);
    };
    const id = window.setInterval(tick, 60_000);
    return () => window.clearInterval(id);
  }, [customRangeOpen, customEndLive, customFrom]);

  // Case Data
  const [caseModalOpen, setCaseModalOpen] = useState<boolean>(false);

  const meta: PatientSidebarMeta = patientMeta ?? {
    patientId: data.patientId,
    firstName: 'Demo',
    lastName: 'Participant',
    birthDate: '01 Jan 1990',
    caseId: data.patientId,
    caseToken: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.demo-case-token',
    status: 'active',
  };

  const patientAge = useMemo(() => computeAgeYears(meta.birthDate), [meta.birthDate]);

  const sourceMap = useMemo(() => {
    const map = new Map<string, SourceInfo>();
    for (const s of data.sources) map.set(s.id, s);
    return map;
  }, [data.sources]);

  const effectiveSourceIds = useMemo(
    () => selectedSourceIds.filter((id) => sourceMap.has(id)),
    [selectedSourceIds, sourceMap],
  );
  const isSourceFiltered =
    effectiveSourceIds.length > 0 && effectiveSourceIds.length < data.sources.length;
  const effectiveSourceSet = useMemo(
    () => new Set(effectiveSourceIds),
    [effectiveSourceIds],
  );

  const customWindowMs = useMemo<[number, number] | null>(() => {
    if (!customRange) return null;
    const fromMs = customRange.start.getTime();
    const toMs = customRange.end.getTime();
    if (Number.isNaN(fromMs) || Number.isNaN(toMs) || fromMs >= toMs) return null;
    return [fromMs, toMs];
  }, [customRange]);

  const activeTimeWindow = useMemo<[number, number]>(() => {
    if (customWindowMs) return customWindowMs;
    const endMs = data.generatedAt ? new Date(data.generatedAt).getTime() : Date.now();
    return [endMs - rangeDays * 86400_000, endMs];
  }, [customWindowMs, data.generatedAt, rangeDays]);

  const resolvedGrafanaUrl = useMemo(() => {
    if (!grafanaUrl) return null;
    try {
      const url = new URL(grafanaUrl, window.location.origin);
      const toMs = customWindowMs ? customWindowMs[1] : Date.now();
      const fromMs = customWindowMs ? customWindowMs[0] : toMs - rangeDays * 86400_000;
      url.searchParams.set('from', String(fromMs));
      url.searchParams.set('to', customRangeOpen && customEndLive ? 'now' : String(toMs));
      if (isDark) {
        url.searchParams.set('theme', 'dark');
      } else {
        url.searchParams.delete('theme');
      }
      return url.toString();
    } catch {
      return grafanaUrl;
    }
  }, [grafanaUrl, customWindowMs, rangeDays, customRangeOpen, customEndLive, isDark]);

  const filteredSeries = useMemo(() => {
    return data.series
      .filter((s) => !isSourceFiltered || effectiveSourceSet.has(s.sourceId))
      .map((s) => {
        if (!customWindowMs) return s;
        const [fromMs, toMs] = customWindowMs;
        return {
          ...s,
          points: s.points.filter((pt) => {
            const t = new Date(pt.ts).getTime();
            return t >= fromMs && t <= toMs;
          }),
        };
      })
      .filter((s) => s.points.length > 0);
  }, [data.series, isSourceFiltered, effectiveSourceSet, customWindowMs]);

  const workoutOverlayRanges = useMemo<WorkoutMarkerRange[]>(() => {
    const raw: WorkoutMarkerRange[] = [];
    for (const s of filteredSeries) {
      if (s.metric !== 'WORKOUT') continue;
      for (const pt of s.points) {
        const dur =
          typeof pt.durationMinutes === 'number' && pt.durationMinutes > 0
            ? pt.durationMinutes
            : pt.value > 0
              ? pt.value
              : 0;
        if (dur <= 0) continue;
        const startMs = new Date(pt.ts).getTime();
        if (!Number.isFinite(startMs)) continue;
        const startDt = new Date(startMs);
        const isLocalMidnight =
          startDt.getHours() === 0 &&
          startDt.getMinutes() === 0 &&
          startDt.getSeconds() === 0;
        if (
          s.sourceId === 'garmin' &&
          !pt.activityType &&
          (startMs % 86_400_000 === 0 || isLocalMidnight)
        ) {
          continue;
        }
        const cleaned = (pt.activityType ?? '')
          .trim()
          .replace(/^WORKOUT_ACTIVITY_TYPE_/i, '')
          .replace(/^ACTIVITY_TYPE_/i, '')
          .replace(/^EXERCISE_TYPE_/i, '');
        const label =
          !cleaned || cleaned.toUpperCase() === 'OTHER' || cleaned.toUpperCase() === 'WORKOUT'
            ? 'Workout'
            : cleaned
              .toLowerCase()
              .split(/[_\s-]+/)
              .filter(Boolean)
              .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
              .join(' ');
        const srcLabel = sourceMap.get(s.sourceId)?.label ?? s.sourceId;
        raw.push({
          startMs,
          endMs: startMs + dur * 60_000,
          label,
          sources: [srcLabel],
          preferredSourceId: s.sourceId,
        });
      }
    }
    if (raw.length === 0) return [];
    raw.sort((a, b) => a.startMs - b.startMs);
    const merged: WorkoutMarkerRange[] = [];
    for (const cur of raw) {
      // Only merge into a single marker when: compatible activity types AND high time overlap (>= 70%)
      const match = merged.find((existing) => {
        const labelsCompatible =
          existing.label === cur.label ||
          existing.label === 'Workout' ||
          cur.label === 'Workout';
        if (!labelsCompatible) return false;
        const overlapMs =
          Math.min(existing.endMs, cur.endMs) - Math.max(existing.startMs, cur.startMs);
        if (overlapMs <= 0) return false;
        const unionMs =
          Math.max(existing.endMs, cur.endMs) - Math.min(existing.startMs, cur.startMs);
        return unionMs > 0 && overlapMs / unionMs >= 0.7;
      });
      if (match) {
        match.startMs = Math.min(match.startMs, cur.startMs);
        match.endMs = Math.max(match.endMs, cur.endMs);
        if (match.label === 'Workout' && cur.label !== 'Workout') {
          match.label = cur.label;
          match.preferredSourceId = cur.preferredSourceId;
        }
        for (const srcName of cur.sources) {
          if (!match.sources.includes(srcName)) {
            match.sources.push(srcName);
          }
        }
      } else {
        merged.push({ ...cur, sources: [...cur.sources] });
      }
    }
    return merged;
  }, [filteredSeries, sourceMap]);

  const metricGroups = useMemo<MetricGroup[]>(() => {
    const byMetric = new Map<string, MetricSeries[]>();
    for (const s of filteredSeries) {
      const key = s.metric.trim().toUpperCase();
      const list = byMetric.get(key) ?? [];
      list.push(s);
      byMetric.set(key, list);
    }
    const groups: MetricGroup[] = [];
    for (const [metric, list] of byMetric.entries()) {
      const first = list[0];
      groups.push({
        config: getMetricConfig(metric, first.label, first.unit, patientAge),
        series: list,
      });
    }
    return groups.sort((a, b) => a.config.order - b.config.order);
  }, [filteredSeries, patientAge]);

  const availableCategories = useMemo<MetricCategory[]>(() => {
    const present = new Set(metricGroups.map((g) => g.config.category));
    return CATEGORY_ORDER.filter((cat) => present.has(cat));
  }, [metricGroups]);

  const effectiveTab: ActiveTab =
    activeTab === 'overview' ||
      activeTab === 'table' ||
      availableCategories.includes(activeTab)
      ? activeTab
      : 'overview';

  const overviewGroups = useMemo(() => {
    const nonHypno = metricGroups.filter((g) => g.config.chartKind !== 'hypnogram');
    const picked: MetricGroup[] = [];
    const usedCategories = new Set<MetricCategory>();
    for (const g of nonHypno) {
      if (picked.length >= 2) break;
      if (!usedCategories.has(g.config.category)) {
        picked.push(g);
        usedCategories.add(g.config.category);
      }
    }
    if (picked.length < 2) {
      for (const g of nonHypno) {
        if (picked.length >= 2) break;
        if (!picked.includes(g)) picked.push(g);
      }
    }
    return picked;
  }, [metricGroups]);

  const tabGroups = useMemo(() => {
    if (effectiveTab === 'overview') return overviewGroups;
    if (effectiveTab === 'table') return metricGroups;
    return metricGroups.filter((g) => g.config.category === effectiveTab);
  }, [effectiveTab, metricGroups, overviewGroups]);

  const kpiGroups = useMemo(
    () => metricGroups.filter((g) => g.config.showKpi).slice(0, 5),
    [metricGroups],
  );

  const hasMultipleSources = data.sources.length > 1;
  const hasOverlappingMetrics = useMemo(
    () => metricGroups.some((g) => g.series.length > 1),
    [metricGroups],
  );

  const sleepStageSourceEntries = useMemo<SleepStageSourceEntry[]>(() => {
    const sleepStageGroup = metricGroups.find((g) => g.config.metric === 'SLEEP_STAGE');
    if (!sleepStageGroup || sleepStageGroup.series.length === 0) return [];
    const best = pickBestSleepSeries(sleepStageGroup.series);
    const ordered = [best, ...sleepStageGroup.series.filter((s) => s !== best)];
    return ordered
      .map((s) => {
        const src = sourceMap.get(s.sourceId);
        return {
          sourceId: s.sourceId,
          label: src?.label ?? s.sourceId,
          color: getSourceColor(s.sourceId, src?.color),
          nights: extractSleepNightSummaries(s),
        };
      })
      .filter((entry) => entry.nights.length > 0);
  }, [metricGroups, sourceMap]);

  const activeSleepStageEntry =
    sleepStageSourceEntries.find((e) => e.sourceId === selectedSleepStageSourceId) ??
    sleepStageSourceEntries[0] ??
    null;

  const renderChartCard = (group: MetricGroup) => (
    <DashboardChartCard
      key={group.config.metric}
      group={group}
      allSeries={data.series}
      sourceMap={sourceMap}
      compareSources={compareSources}
      isDark={isDark}
      patientAge={patientAge}
      activeTimeWindow={activeTimeWindow}
      showZoomControls={showZoomControls}
      showWorkoutMarkers={showWorkoutMarkers}
      workoutOverlayRanges={workoutOverlayRanges}
      selectedSleepNightIdx={selectedSleepNightIdx}
      onSelectSleepNightIdx={setSelectedSleepNightIdx}
      sleepDurationView={sleepDurationView}
      onChangeSleepDurationView={setSleepDurationView}
      sleepSegmentView={sleepSegmentView}
      onChangeSleepSegmentView={setSleepSegmentView}
      sleepStageSourceEntries={sleepStageSourceEntries}
      activeSleepStageEntry={activeSleepStageEntry}
      onSelectSleepStageSourceId={setSelectedSleepStageSourceId}
      cumulativeViewMode={cumulativeViewMode}
      onChangeCumulativeViewMode={setCumulativeViewMode}
      focusedWorkout={focusedWorkout}
      onFocusWorkout={setFocusedWorkout}
      onSelectTab={setActiveTab}
      onZoomRangeChange={onZoomRangeChange}
    />
  );

  const summaryRangeLabel = useMemo(() => {
    if (customRangeOpen) return 'Custom';
    if (rangeDays <= 0) return '0h';
    if (rangeDays === 1) return '24h';
    const totalHours = rangeDays * 24;
    if (rangeDays < 1 || !Number.isInteger(rangeDays)) {
      if (totalHours < 1) return `${Math.max(1, Math.round(totalHours * 60))}m`;
      const roundedHours = Math.round(totalHours * 10) / 10;
      return `${roundedHours}h`;
    }
    return `${rangeDays}d`;
  }, [customRangeOpen, rangeDays]);

  const renderSummaryTable = (groups: MetricGroup[], compact = false) => (
    <DashboardSummaryTable
      groups={groups}
      compact={compact}
      rangeLabel={summaryRangeLabel}
      sourceMap={sourceMap}
      onSelectTab={setActiveTab}
    />
  );

  return (
    <>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[260px_minmax(0,1fr)] lg:items-start">
        {/* Left Sidebar: Patient Info + Connected Sources + Optional Dev Switcher */}
        <DashboardSidebar
          meta={meta}
          patientAge={patientAge}
          activeMetricCount={metricGroups.length}
          onSaveNotes={onSaveNotes}
          onOpenCaseModal={() => setCaseModalOpen(true)}
          resolvedGrafanaUrl={resolvedGrafanaUrl}
          sources={data.sources}
          sourceMap={sourceMap}
          hasMultipleSources={hasMultipleSources}
          hasOverlappingMetrics={hasOverlappingMetrics}
          isSourceFiltered={isSourceFiltered}
          effectiveSourceIds={effectiveSourceIds}
          effectiveSourceSet={effectiveSourceSet}
          onSelectSourceIds={setSelectedSourceIds}
          compareSources={compareSources}
          onToggleCompareSources={() => setCompareSources((v) => !v)}
          sidebarFooter={sidebarFooter}
        />

        {/* Main Content Area */}
        <div className="min-w-0 space-y-4">
          {/* In Page Tab Bar */}
          <DashboardTopBar
            effectiveTab={effectiveTab}
            availableCategories={availableCategories}
            metricGroups={metricGroups}
            onSelectTab={setActiveTab}
            rangeDays={rangeDays}
            onRangeDaysChange={onRangeDaysChange}
            customRange={customRange}
            onCustomRangeChange={onCustomRangeChange}
            customRangeOpen={customRangeOpen}
            onChangeCustomRangeOpen={setCustomRangeOpen}
            customFrom={customFrom}
            onChangeCustomFrom={setCustomFrom}
            customTo={customTo}
            onChangeCustomTo={setCustomTo}
            customEndLive={customEndLive}
            onChangeCustomEndLive={setCustomEndLive}
            onApplyCustomRange={applyCustomRange}
            activeTimeWindow={activeTimeWindow}
            onJumpToLatest={onJumpToLatest}
            jumpingToLatest={jumpingToLatest}
            liveMode={liveMode}
            onLiveModeChange={onLiveModeChange}
            fullResolution={fullResolution}
            onFullResolutionChange={onFullResolutionChange}
            onRefresh={onRefresh}
            showZoomControls={showZoomControls}
            onChangeShowZoomControls={setShowZoomControls}
            showWorkoutMarkers={showWorkoutMarkers}
            onChangeShowWorkoutMarkers={setShowWorkoutMarkers}
            hasWorkoutMarkers={workoutOverlayRanges.length > 0}
            generatedAt={data.generatedAt}
            canResetView={
              rangeDays !== 7 ||
              Boolean(customRange) ||
              customRangeOpen ||
              isSourceFiltered ||
              activeTab !== 'overview' ||
              !compareSources
            }
            onResetView={() => {
              setCustomRangeOpen(false);
              setCustomEndLive(false);
              onCustomRangeChange?.(null);
              onRangeDaysChange?.(7);
              setSelectedSourceIds([]);
              setActiveTab('overview');
              setCompareSources(true);
            }}
          />

          {effectiveTab === 'overview' ? (
            <div className="space-y-4">
              <DashboardKpiGrid
                kpiGroups={kpiGroups}
                sourceMap={sourceMap}
                onSelectTab={setActiveTab}
              />


              <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                {tabGroups.map((group) => renderChartCard(group))}
              </div>

              {renderSummaryTable(metricGroups, true)}
            </div>
          ) : effectiveTab === 'table' ? (
            renderSummaryTable(metricGroups, false)
          ) : (
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              {tabGroups.map((group) => renderChartCard(group))}
            </div>
          )}
        </div>
      </div>

      <CaseQrModal
        open={caseModalOpen}
        onClose={() => setCaseModalOpen(false)}
        meta={meta}
        patientAge={patientAge}
      />
    </>
  );
}
