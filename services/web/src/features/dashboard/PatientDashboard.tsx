import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  ArrowDownRight,
  ArrowUpRight,
  CalendarRange,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Minus,
  Plus,
  // Printer,
  RefreshCw,
  RotateCcw,
  SkipForward,
  Table2,
  X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useTheme } from '@/context/ThemeContext';
import { DateTimeSplitInput } from './components/DateTimeSplitInput';
import { DashboardChartCard, type FocusedWorkoutRef } from './components/DashboardChartCard';
import { DashboardSummaryTable } from './components/DashboardSummaryTable';
import { DashboardSidebar } from './components/DashboardSidebar';
import { CaseQrModal } from './components/CaseQrModal';
import {
  loadCustomRangePresets,
  loadSessionValue,
  saveCustomRangePresets,
  saveSessionValue,
  type RangePreset,
} from './dashboardSession';
import {
  CATEGORY_LABELS,
  CATEGORY_ORDER,
  getMetricConfig,
  getSourceColor,
} from './metricRegistry';
import type { DashboardPayload, MetricCategory, MetricSeries, SourceInfo } from './types';
import {
  QUICK_SUGGESTION_PRESETS,
  RANGE_OPTIONS,
  WINDOW_STEP_PRESETS,
  computeAgeYears,
  formatNum,
  loadSelectedSources,
  toDatetimeLocalInput,
  type ActiveTab,
  type CumulativeViewMode,
  type MetricGroup,
  type SleepDurationViewMode,
  type SleepSegmentViewMode,
  type WindowStepConfig,
  type WorkoutMarkerRange,
} from './charts/dashboardFormatters';
import {
  extractSleepNightSummaries,
  pickBestSleepSeries,
  type SleepStageSourceEntry,
} from './charts/sleepCharts';
import { summarizeGroup } from './charts/metricCharts';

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

  // User-defined range presets & sliding window step
  const [customPresets, setCustomPresets] = useState<RangePreset[]>(() => loadCustomRangePresets());
  const [presetMenuOpen, setPresetMenuOpen] = useState<boolean>(false);
  const [newPresetAmount, setNewPresetAmount] = useState<string>('6');
  const [newPresetUnit, setNewPresetUnit] = useState<'h' | 'd'>('h');
  const [windowStep, setWindowStep] = useState<WindowStepConfig>(() => {
    const saved = loadSessionValue<WindowStepConfig | string>('wearables.dashboard.windowStep', {
      label: '1h',
      ms: 3600_000,
    });
    if (saved && typeof saved === 'object' && typeof saved.label === 'string') {
      return saved;
    }
    return { label: '1h', ms: 3600_000 };
  });
  const [stepMenuOpen, setStepMenuOpen] = useState<boolean>(false);
  const [customStepAmount, setCustomStepAmount] = useState<string>('2');
  const [customStepUnit, setCustomStepUnit] = useState<'m' | 'h' | 'd'>('h');
  const presetMenuRef = useRef<HTMLDivElement | null>(null);
  const stepMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    saveCustomRangePresets(customPresets);
  }, [customPresets]);

  useEffect(() => {
    saveSessionValue('wearables.dashboard.windowStep', windowStep);
  }, [windowStep]);

  useEffect(() => {
    if (!presetMenuOpen && !stepMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (presetMenuOpen && presetMenuRef.current && !presetMenuRef.current.contains(target)) {
        setPresetMenuOpen(false);
      }
      if (stepMenuOpen && stepMenuRef.current && !stepMenuRef.current.contains(target)) {
        setStepMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [presetMenuOpen, stepMenuOpen]);

  const allRangeOptions = useMemo(() => {
    const byKey = new Map<number, RangePreset & { isCustom: boolean }>();
    for (const opt of RANGE_OPTIONS) {
      byKey.set(Math.round(opt.days * 1440), { ...opt, isCustom: false });
    }
    for (const opt of customPresets) {
      const k = Math.round(opt.days * 1440);
      if (!byKey.has(k)) {
        byKey.set(k, { ...opt, isCustom: true });
      }
    }
    return Array.from(byKey.values()).sort((a, b) => a.days - b.days);
  }, [customPresets]);

  const addAndSelectPreset = (preset: RangePreset) => {
    const key = Math.round(preset.days * 1440);
    const existsInDefaults = RANGE_OPTIONS.some((o) => Math.round(o.days * 1440) === key);
    if (!existsInDefaults) {
      setCustomPresets((prev) => {
        if (prev.some((p) => Math.round(p.days * 1440) === key)) return prev;
        return [...prev, preset];
      });
    }
    setCustomRangeOpen(false);
    setCustomEndLive(false);
    onCustomRangeChange?.(null);
    onRangeDaysChange?.(preset.days);
    setPresetMenuOpen(false);
  };

  const removeCustomPreset = (days: number) => {
    const key = Math.round(days * 1440);
    setCustomPresets((prev) => prev.filter((p) => Math.round(p.days * 1440) !== key));
  };

  const handleShiftWindow = (direction: -1 | 1) => {
    if (!onCustomRangeChange) return;
    const nowMs = Date.now();
    const baseEndMs = customRange?.end.getTime() ?? nowMs;
    const baseStartMs = customRange?.start.getTime() ?? baseEndMs - rangeDays * 86400_000;
    const windowWidthMs = Math.max(60_000, baseEndMs - baseStartMs);
    const stepMs = windowStep.ms ?? windowWidthMs;

    let nextStartMs = baseStartMs + direction * stepMs;
    let nextEndMs = baseEndMs + direction * stepMs;

    if (direction > 0 && nextEndMs >= nowMs) {
      nextEndMs = nowMs;
      nextStartMs = nowMs - windowWidthMs;
    }

    onCustomRangeChange({ start: new Date(nextStartMs), end: new Date(nextEndMs) });
  };

  const canShiftForward = Boolean(
    customRange && customRange.end.getTime() < Date.now() - 30_000,
  );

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
        if (s.sourceId === 'garmin' && !pt.activityType && startMs % 86_400_000 === 0) continue;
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
    const merged: WorkoutMarkerRange[] = [{ ...raw[0], sources: [...raw[0].sources] }];
    for (let i = 1; i < raw.length; i += 1) {
      const cur = raw[i];
      const last = merged[merged.length - 1];
      const overlapMs = Math.min(last.endMs, cur.endMs) - Math.max(last.startMs, cur.startMs);
      const minDurMs = Math.max(1, Math.min(last.endMs - last.startMs, cur.endMs - cur.startMs));
      // Only merge into a single marker when two providers recorded the same workout (>= 50% overlap of the shorter session); keep back-to-back workouts separate
      if (overlapMs >= minDurMs * 0.5) {
        last.endMs = Math.max(last.endMs, cur.endMs);
        if (last.label === 'Workout' && cur.label !== 'Workout') {
          last.label = cur.label;
          last.preferredSourceId = cur.preferredSourceId;
        }
        for (const srcName of cur.sources) {
          if (!last.sources.includes(srcName)) {
            last.sources.push(srcName);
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

  const renderSummaryTable = (groups: MetricGroup[], compact = false) => (
    <DashboardSummaryTable
      groups={groups}
      compact={compact}
      rangeLabel={customRangeOpen ? 'Custom' : `${rangeDays}d`}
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
          <div className="space-y-2 border-b border-border pb-2 print:hidden">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <nav className="flex flex-wrap items-center gap-1" aria-label="Dashboard sections">
                <button
                  type="button"
                  onClick={() => setActiveTab('overview')}
                  className={`px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${effectiveTab === 'overview'
                    ? 'text-foreground bg-muted/70'
                    : 'text-muted-foreground hover:text-foreground hover:bg-muted/40'
                    }`}
                >
                  Overview
                </button>
                {availableCategories.map((cat) => {
                  const count = metricGroups.filter((g) => g.config.category === cat).length;
                  const isActive = effectiveTab === cat;
                  return (
                    <button
                      key={cat}
                      type="button"
                      onClick={() => setActiveTab(cat)}
                      className={`px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${isActive
                        ? 'text-foreground bg-muted/70'
                        : 'text-muted-foreground hover:text-foreground hover:bg-muted/40'
                        }`}
                    >
                      {CATEGORY_LABELS[cat]}
                      <span className="ml-1.5 text-xs opacity-60">{count}</span>
                    </button>
                  );
                })}
                <button
                  type="button"
                  onClick={() => setActiveTab('table')}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium transition-colors rounded-md ${effectiveTab === 'table'
                    ? 'text-foreground bg-muted/70'
                    : 'text-muted-foreground hover:text-foreground hover:bg-muted/40'
                    }`}
                >
                  <Table2 className="h-3.5 w-3.5" />
                  Table
                </button>
              </nav>

              <div className="flex flex-wrap items-center gap-1.5">
                {onRangeDaysChange ? (
                  <div ref={presetMenuRef} className="relative inline-flex rounded-lg border border-border bg-muted/30 p-0.5">
                    {allRangeOptions.map((opt) => (
                      <button
                        key={opt.days}
                        type="button"
                        onClick={() => {
                          setCustomRangeOpen(false);
                          setPresetMenuOpen(false);
                          onCustomRangeChange?.(null);
                          onRangeDaysChange(opt.days);
                        }}
                        className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${!customRangeOpen && Math.abs(rangeDays - opt.days) < 1e-4
                          ? 'bg-primary text-primary-foreground'
                          : 'text-muted-foreground hover:text-foreground'
                          }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => setPresetMenuOpen((v) => !v)}
                      title="Add or manage custom range presets"
                      className={`inline-flex items-center justify-center rounded-md px-1.5 py-1 text-xs font-medium transition-colors ${presetMenuOpen
                        ? 'bg-muted text-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setPresetMenuOpen(false);
                        if (!customRangeOpen) {
                          const baseEnd = customRange?.end ?? (data.generatedAt ? new Date(data.generatedAt) : new Date());
                          const baseStart = customRange?.start ?? new Date(baseEnd.getTime() - rangeDays * 86400_000);
                          setCustomFrom(toDatetimeLocalInput(baseStart));
                          setCustomTo(toDatetimeLocalInput(baseEnd));
                          setCustomEndLive(false);
                          setCustomRangeOpen(true);
                        } else {
                          setCustomRangeOpen(false);
                          setCustomEndLive(false);
                          if (customRange) onCustomRangeChange?.(null);
                        }
                      }}
                      className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${customRangeOpen
                        ? 'bg-primary text-primary-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      <CalendarRange className="h-3 w-3" />
                      Custom
                    </button>

                    {presetMenuOpen ? (
                      <div className="absolute right-0 top-full z-30 mt-1.5 w-64 rounded-xl border border-border bg-card p-3 shadow-lg space-y-2.5">
                        <div className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                          Quick Presets
                        </div>
                        <div className="flex flex-wrap gap-1">
                          {QUICK_SUGGESTION_PRESETS.map((sug) => {
                            const exists = customPresets.some(
                              (p) => Math.round(p.days * 1440) === Math.round(sug.days * 1440),
                            );
                            return (
                              <button
                                key={sug.label}
                                type="button"
                                onClick={() => addAndSelectPreset(sug)}
                                className={`rounded-md border px-2 py-0.5 text-xs font-medium transition-colors ${exists
                                  ? 'border-primary/40 bg-primary/15 text-primary'
                                  : 'border-border bg-muted/30 text-muted-foreground hover:text-foreground'
                                  }`}
                              >
                                +{sug.label}
                              </button>
                            );
                          })}
                        </div>

                        <div className="border-t border-border/60 pt-2 space-y-1.5">
                          <div className="text-[11px] font-medium text-muted-foreground">
                            Custom duration
                          </div>
                          <div className="flex items-center gap-1.5">
                            <input
                              type="number"
                              min={1}
                              max={365}
                              value={newPresetAmount}
                              onChange={(e) => setNewPresetAmount(e.target.value)}
                              className="w-16 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground outline-none focus:ring-1 focus:ring-primary/50"
                            />
                            <select
                              value={newPresetUnit}
                              onChange={(e) => setNewPresetUnit(e.target.value as 'h' | 'd')}
                              className="rounded-md border border-border bg-background px-1.5 py-1 text-xs text-foreground outline-none"
                            >
                              <option value="h">hours</option>
                              <option value="d">days</option>
                            </select>
                            <button
                              type="button"
                              onClick={() => {
                                const n = Number(newPresetAmount);
                                if (!Number.isFinite(n) || n <= 0) return;
                                const days = newPresetUnit === 'h' ? n / 24 : n;
                                const label = `${Math.round(n)}${newPresetUnit}`;
                                addAndSelectPreset({ label, days });
                              }}
                              className="ml-auto rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground hover:opacity-90"
                            >
                              Add
                            </button>
                          </div>
                        </div>

                        {customPresets.length > 0 ? (
                          <div className="border-t border-border/60 pt-2 space-y-1">
                            <div className="text-[11px] font-medium text-muted-foreground">
                              Saved custom presets
                            </div>
                            <div className="flex flex-wrap gap-1">
                              {customPresets.map((p) => (
                                <span
                                  key={p.days}
                                  className="inline-flex items-center gap-1 rounded-md border border-border bg-muted/40 px-2 py-0.5 text-xs text-foreground"
                                >
                                  {p.label}
                                  <button
                                    type="button"
                                    onClick={() => removeCustomPreset(p.days)}
                                    title={`Remove ${p.label}`}
                                    className="text-muted-foreground hover:text-destructive"
                                  >
                                    <X className="h-3 w-3" />
                                  </button>
                                </span>
                              ))}
                            </div>
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                ) : null}
                {onCustomRangeChange ? (
                  <div
                    ref={stepMenuRef}
                    className="relative inline-flex items-center rounded-lg border border-border bg-muted/30 p-0.5"
                    title="Slide time window backward or forward"
                  >
                    <button
                      type="button"
                      onClick={() => handleShiftWindow(-1)}
                      title={`Shift window back by ${windowStep.ms === null ? '1 window' : windowStep.label}`}
                      className="inline-flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setPresetMenuOpen(false);
                        setStepMenuOpen((v) => !v);
                      }}
                      title="Configure slide step size"
                      className={`rounded-md px-1.5 py-0.5 text-[11px] font-medium transition-colors ${stepMenuOpen
                        ? 'bg-muted text-foreground'
                        : 'text-muted-foreground hover:text-foreground'
                        }`}
                    >
                      ±{windowStep.label}
                    </button>
                    <button
                      type="button"
                      disabled={!canShiftForward}
                      onClick={() => handleShiftWindow(1)}
                      title={`Shift window forward by ${windowStep.ms === null ? '1 window' : windowStep.label}`}
                      className="inline-flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>

                    {stepMenuOpen ? (
                      <div className="absolute right-0 top-full z-30 mt-1.5 w-60 rounded-xl border border-border bg-card p-3 shadow-lg space-y-2.5">
                        <div className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                          Slide Step
                        </div>
                        <div className="flex flex-wrap gap-1">
                          {WINDOW_STEP_PRESETS.map((opt) => {
                            const active =
                              windowStep.ms === opt.ms && windowStep.label === opt.label;
                            return (
                              <button
                                key={opt.label}
                                type="button"
                                onClick={() => {
                                  setWindowStep(opt);
                                  setStepMenuOpen(false);
                                }}
                                className={`rounded-md border px-2 py-0.5 text-xs font-medium transition-colors ${active
                                  ? 'border-primary/40 bg-primary/15 text-primary'
                                  : 'border-border bg-muted/30 text-muted-foreground hover:text-foreground'
                                  }`}
                              >
                                ±{opt.label}
                              </button>
                            );
                          })}
                        </div>
                        <div className="border-t border-border/60 pt-2 space-y-1.5">
                          <div className="text-[11px] font-medium text-muted-foreground">
                            Custom step
                          </div>
                          <div className="flex items-center gap-1.5">
                            <input
                              type="number"
                              min={1}
                              max={365}
                              value={customStepAmount}
                              onChange={(e) => setCustomStepAmount(e.target.value)}
                              className="w-16 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground outline-none focus:ring-1 focus:ring-primary/50"
                            />
                            <select
                              value={customStepUnit}
                              onChange={(e) =>
                                setCustomStepUnit(e.target.value as 'm' | 'h' | 'd')
                              }
                              className="rounded-md border border-border bg-background px-1.5 py-1 text-xs text-foreground outline-none"
                            >
                              <option value="m">min</option>
                              <option value="h">hours</option>
                              <option value="d">days</option>
                            </select>
                            <button
                              type="button"
                              onClick={() => {
                                const n = Number(customStepAmount);
                                if (!Number.isFinite(n) || n <= 0) return;
                                const unitMs =
                                  customStepUnit === 'm'
                                    ? 60_000
                                    : customStepUnit === 'h'
                                      ? 3600_000
                                      : 86400_000;
                                setWindowStep({
                                  label: `${Math.round(n)}${customStepUnit}`,
                                  ms: Math.round(n) * unitMs,
                                });
                                setStepMenuOpen(false);
                              }}
                              className="ml-auto rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground hover:opacity-90"
                            >
                              Set
                            </button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </div>
                ) : null}
                {onJumpToLatest ? (
                  <button
                    type="button"
                    disabled={jumpingToLatest}
                    onClick={onJumpToLatest}
                    title="Jump time window to the most recent recorded data"
                    className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/30 px-2.5 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <SkipForward className="h-3 w-3" />
                    {jumpingToLatest ? 'Finding…' : 'Latest'}
                  </button>
                ) : null}
                {onLiveModeChange ? (
                  <button
                    type="button"
                    onClick={() => onLiveModeChange(!liveMode)}
                    title={liveMode ? 'Live updates active' : 'Enable live updates'}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${liveMode
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
                      : 'border-border bg-muted/30 text-muted-foreground hover:text-foreground'
                      }`}
                  >
                    <span
                      className={`h-2 w-2 rounded-full ${liveMode ? 'bg-emerald-500 animate-pulse' : 'bg-muted-foreground/40'
                        }`}
                    />
                    Live
                  </button>
                ) : null}
                {onRefresh ? (
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-8 w-8"
                    title="Refresh data"
                    onClick={onRefresh}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </Button>
                ) : null}
                {rangeDays !== 7 ||
                  customRange ||
                  customRangeOpen ||
                  isSourceFiltered ||
                  activeTab !== 'overview' ||
                  !compareSources ? (
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-8 w-8 text-muted-foreground hover:text-foreground"
                    title="Reset view to defaults (7d, Overview, All sources)"
                    onClick={() => {
                      setCustomRangeOpen(false);
                      setCustomEndLive(false);
                      onCustomRangeChange?.(null);
                      onRangeDaysChange?.(7);
                      setSelectedSourceIds([]);
                      setActiveTab('overview');
                      setCompareSources(true);
                    }}
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                  </Button>
                ) : null}
                {/* PDF button temporarily hidden
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  disabled
                  className="h-8 w-8 opacity-40 cursor-not-allowed"
                  title="Print/PDF (coming soon)"
                >
                  <Printer className="h-3.5 w-3.5" />
                </Button>
                */}
              </div>
            </div>

            {customRangeOpen ? (
              <div className="flex flex-wrap items-center gap-3 pt-1 text-xs">
                <div className="flex items-center gap-2 text-muted-foreground">
                  <span>From</span>
                  <DateTimeSplitInput
                    value={customFrom}
                    maxDate={customTo.split('T')[0]}
                    onChange={setCustomFrom}
                  />
                </div>
                <div className="flex items-center gap-2 text-muted-foreground">
                  <span>Until</span>
                  <DateTimeSplitInput
                    value={customTo}
                    minDate={customFrom.split('T')[0]}
                    disabled={customEndLive}
                    onChange={(next) => {
                      setCustomEndLive(false);
                      setCustomTo(next);
                    }}
                  />
                </div>
                <button
                  type="button"
                  onClick={() => {
                    const nextTo = toDatetimeLocalInput(new Date());
                    setCustomEndLive(false);
                    setCustomTo(nextTo);
                  }}
                  title="Set Until to current local time"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
                >
                  <Clock className="h-3 w-3" />
                  Set to Now
                </button>
                {(() => {
                  const appliedFrom = toDatetimeLocalInput(new Date(activeTimeWindow[0]));
                  const appliedTo = toDatetimeLocalInput(new Date(activeTimeWindow[1]));
                  const draftStartMs = new Date(customFrom).getTime();
                  const draftEndMs = customEndLive ? Date.now() : new Date(customTo).getTime();
                  const isInvalid =
                    Number.isNaN(draftStartMs) ||
                    Number.isNaN(draftEndMs) ||
                    draftStartMs >= draftEndMs;
                  const isDirty =
                    customFrom !== appliedFrom || (!customEndLive && customTo !== appliedTo);
                  return (
                    <div className="inline-flex items-center gap-2">
                      <button
                        type="button"
                        disabled={isInvalid}
                        onClick={() => applyCustomRange(customFrom, customTo, customEndLive)}
                        className={`inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1 text-xs font-medium text-primary-foreground transition-all hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 ${isDirty && !isInvalid ? 'ring-2 ring-primary/40' : 'opacity-75'
                          }`}
                      >
                        {isDirty && !isInvalid ? (
                          <span className="h-1.5 w-1.5 rounded-full bg-amber-300" />
                        ) : null}
                        Apply
                      </button>
                      {isInvalid ? (
                        <span className="text-[11px] text-destructive">
                          From must be before Until
                        </span>
                      ) : isDirty ? (
                        <span className="text-[11px] text-amber-500 dark:text-amber-400">
                          Not applied
                        </span>
                      ) : null}
                    </div>
                  );
                })()}
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
                <div className="inline-flex items-center gap-2">
                  <span className="opacity-70">Ctrl + Scroll to zoom · Double-click to reset</span>
                  <button
                    type="button"
                    onClick={() => setShowZoomControls((v) => !v)}
                    className={`rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${showZoomControls
                      ? 'border-primary/40 bg-primary/15 text-primary'
                      : 'border-border/40 text-muted-foreground/70 hover:text-muted-foreground'
                      }`}
                  >
                    Zoom controls
                  </button>
                  {workoutOverlayRanges.length > 0 ? (
                    <button
                      type="button"
                      onClick={() => setShowWorkoutMarkers((v) => !v)}
                      title="Show workout time bands on line charts"
                      className={`rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${showWorkoutMarkers
                        ? 'border-sky-500/40 bg-sky-500/15 text-sky-400'
                        : 'border-border/40 text-muted-foreground/70 hover:text-muted-foreground'
                        }`}
                    >
                      Workout markers
                    </button>
                  ) : null}
                </div>
                <div className="inline-flex items-center gap-2">
                  <div className="inline-flex items-center gap-1.5">
                    <Clock className="h-3 w-3 opacity-70" />
                    <span>
                      {new Date(activeTimeWindow[0]).toLocaleDateString('en-GB', {
                        day: '2-digit',
                        month: 'short',
                        year: 'numeric',
                      })}{' '}
                      {new Date(activeTimeWindow[0]).toLocaleTimeString('en-GB', {
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      })}{' '}
                      -{' '}
                      {new Date(activeTimeWindow[1]).toLocaleDateString('en-GB', {
                        day: '2-digit',
                        month: 'short',
                        year: 'numeric',
                      })}{' '}
                      {new Date(activeTimeWindow[1]).toLocaleTimeString('en-GB', {
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      })}
                    </span>
                  </div>
                  {onFullResolutionChange ? (
                    <button
                      type="button"
                      aria-pressed={fullResolution}
                      onClick={() => onFullResolutionChange(!fullResolution)}
                      title={
                        fullResolution
                          ? 'Full resolution active - click to switch back to auto downsampling'
                          : 'Auto downsampling (>48h) - click to load all raw points'
                      }
                      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${fullResolution
                          ? 'border-primary bg-primary text-primary-foreground'
                          : 'border-border/50 text-muted-foreground/70 hover:border-border hover:text-foreground'
                        }`}
                    >
                      {fullResolution ? <Check className="h-2.5 w-2.5" /> : null}
                      Full res
                    </button>
                  ) : null}
                </div>
              </div>
            )}
          </div>

          {effectiveTab === 'overview' ? (
            <div className="space-y-4">
              {kpiGroups.length > 0 ? (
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
                        onClick={() => setActiveTab(group.config.category)}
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
              ) : null}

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
