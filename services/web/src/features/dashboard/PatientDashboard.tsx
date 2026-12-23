import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import QRCode from 'qrcode';
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  CalendarRange,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  Layers,
  Maximize2,
  Minus,
  Pencil,
  Plus,
  // Printer,
  QrCode,
  RefreshCw,
  RotateCcw,
  SkipForward,
  Table2,
  UserRound,
  X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useTheme } from '@/context/ThemeContext';
import { EChartBox } from './EChartBox';
import { WorkoutTimelineCard } from './WorkoutTimelineCard';
import { DateTimeSplitInput } from './DateTimeSplitInput';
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
import type { DashboardPayload, MetricCategory, MetricSeries, SleepStage, SourceInfo } from './types';
import {
  QUICK_SUGGESTION_PRESETS,
  RANGE_OPTIONS,
  SLEEP_STAGE_META,
  WINDOW_STEP_PRESETS,
  computeAgeYears,
  formatMinutes,
  formatNum,
  formatRelativeSync,
  loadSelectedSources,
  toDatetimeLocalInput,
  type ActiveTab,
  type CumulativeViewMode,
  type MetricGroup,
  type SleepDurationViewMode,
  type SleepSegmentViewMode,
  type WindowStepConfig,
  type WorkoutMarkerRange,
} from './dashboardFormatters';
import {
  buildSleepNightlyBarOption,
  buildSleepScheduleOption,
  buildSleepSingleNightDonutOption,
  buildSleepStagesStackedOption,
  computeSleepBlocks,
  extractSleepNightSummaries,
  pickBestSleepSeries,
  renderSingleNightScheduleView,
  splitSleepSessions,
  type SleepStageSourceEntry,
} from './sleepCharts';
import {
  buildChartOption,
  buildCumulativeBarOption,
  renderSingleReadingView,
  summarizeGroup,
} from './metricCharts';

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
  const [focusedWorkout, setFocusedWorkout] = useState<{
    startMs: number;
    sourceId?: string;
    label?: string;
    nonce: number;
  } | null>(null);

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
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [qrRevealed, setQrRevealed] = useState<boolean>(false);
  const [qrExpanded, setQrExpanded] = useState<boolean>(false);
  const [copiedToken, setCopiedToken] = useState<boolean>(false);
  const [editingNotes, setEditingNotes] = useState<boolean>(false);
  const [notesDraft, setNotesDraft] = useState<string>('');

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

  useEffect(() => {
    setQrRevealed(false);
    setQrExpanded(false);
    if (!caseModalOpen) return;
    let cancelled = false;
    void QRCode.toDataURL(meta.caseToken, { width: 560, margin: 1 }).then((url) => {
      if (!cancelled) setQrDataUrl(url);
    });
    return () => {
      cancelled = true;
    };
  }, [caseModalOpen, meta.caseToken]);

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

  const renderChartCard = (group: MetricGroup) => {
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
    const singleSource =
      group.series.length === 1
        ? sourceMap.get(group.series[0].sourceId)?.label ?? group.series[0].sourceId
        : null;
    const sleepSummary = activeSleepSeries ? computeSleepBlocks(activeSleepSeries) : null;
    const sleepNightLabel = (() => {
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
      const srcLabel = activeSleepSeries
        ? sourceMap.get(activeSleepSeries.sourceId)?.label ?? activeSleepSeries.sourceId
        : null;
      return srcLabel ? `${rangeStr} · ${srcLabel}` : rangeStr;
    })();
    const cardTitle =
      isHypnogram && sleepSessions.length > 1 ? 'Sleep Stages' : group.config.label;

    return (
      <div
        key={group.config.metric}
        className={`surface-card p-4 ${isWide ? 'xl:col-span-2' : ''}`}
      >
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">{cardTitle}</h3>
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
                      onClick={() => setSleepDurationView(mode.id)}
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
                          onClick={() => setSelectedSleepStageSourceId(entry.sourceId)}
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
                    onClick={() => setSleepSegmentView(mode.id)}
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
                      onClick={() => setCumulativeViewMode(mode.id)}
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
                  onClick={() => setSelectedSleepNightIdx(Math.max(0, activeSleepIdx - 1))}
                  title="Previous night"
                  className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                >
                  <ChevronLeft className="h-3 w-3" />
                </button>
                <span className="px-1 font-medium text-foreground">
                  {sleepNightLabel}
                </span>
                <span className="text-[10px] opacity-70">
                  ({activeSleepIdx + 1}/{sleepSessions.length})
                </span>
                <button
                  type="button"
                  disabled={activeSleepIdx >= sleepSessions.length - 1}
                  onClick={() =>
                    setSelectedSleepNightIdx(
                      Math.min(sleepSessions.length - 1, activeSleepIdx + 1),
                    )
                  }
                  title="Next night"
                  className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                >
                  <ChevronRight className="h-3 w-3" />
                </button>
              </div>
            ) : sleepNightLabel ? (
              <span className="text-xs font-normal text-muted-foreground">
                {sleepNightLabel}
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
            <span className="text-[11px] text-muted-foreground">
              {group.config.unit || CATEGORY_LABELS[group.config.category]}
              {group.config.referenceBand
                ? ` · Ref ${group.config.referenceBand[0]}-${group.config.referenceBand[1]}${group.config.ageAdjustedReference && patientAge !== null
                  ? ` (age ${patientAge})`
                  : ''
                }`
                : ''}
              {singleSource ? ` · ${singleSource}` : ''}
            </span>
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
            allSeries={data.series}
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
                      setFocusedWorkout((prev) => ({
                        startMs,
                        sourceId: marker?.preferredSourceId,
                        label: marker?.label,
                        nonce: (prev?.nonce ?? 0) + 1,
                      }));
                      setActiveTab('activity');
                    }
                  }
                }
                : undefined
            }
          />
        )}
      </div>
    );
  };

  const renderSummaryTable = (groups: MetricGroup[], compact = false) => {
    const rows = groups.filter((g) => g.config.chartKind !== 'hypnogram');
    if (rows.length === 0) return null;
    const rangeLabel = customRangeOpen ? 'Custom' : `${rangeDays}d`;
    return (
      <div className="surface-card overflow-hidden p-4">
        <div className="mb-2.5 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-foreground">
            {compact ? `Summary (${rangeLabel})` : `All Metrics - Clinical Summary (${rangeLabel})`}
          </h3>
          {compact ? (
            <button
              type="button"
              onClick={() => setActiveTab('table')}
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
                        onClick={() => setActiveTab(group.config.category)}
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
  };

  return (
    <>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[260px_minmax(0,1fr)] lg:items-start">
        {/* Left Sidebar: Patient Info + Connected Sources + Optional Dev Switcher */}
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
                <dd className="font-medium text-foreground">{metricGroups.length} active</dd>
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
                onClick={() => setCaseModalOpen(true)}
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
                  onClick={() => setSelectedSourceIds([])}
                  className="text-[11px] font-medium text-primary hover:underline"
                >
                  Show all
                </button>
              ) : null}
            </div>

            <div className="space-y-1">
              {data.sources.map((src) => {
                const color = getSourceColor(src.id, src.color);
                const isSelected = isSourceFiltered && effectiveSourceSet.has(src.id);
                const isDimmed = isSourceFiltered && !isSelected;
                return (
                  <button
                    key={src.id}
                    type="button"
                    disabled={!hasMultipleSources}
                    onClick={() =>
                      setSelectedSourceIds((prev) => {
                        const valid = prev.filter((id) => sourceMap.has(id));
                        const next = valid.includes(src.id)
                          ? valid.filter((id) => id !== src.id)
                          : [...valid, src.id];
                        return next.length === 0 || next.length >= data.sources.length ? [] : next;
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
                  onClick={() => setCompareSources((v) => !v)}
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

      {/* Case Data */}
      {caseModalOpen ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => setCaseModalOpen(false)}
        >
          <div
            className="surface-card max-h-[88vh] w-full max-w-2xl overflow-y-auto overflow-x-hidden p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-border pb-3">
              <h2 className="text-base font-semibold text-foreground">Case Data & Study QR</h2>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() => setCaseModalOpen(false)}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-[minmax(0,1fr)_196px]">
              <div className="min-w-0 space-y-3 text-xs">
                <div>
                  <p className="mb-1.5 font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Patient
                  </p>
                  <div className="space-y-1.5">
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Patient ID</div>
                      <div className="font-mono text-foreground break-all">{meta.patientId}</div>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <div className="rounded-lg border border-border px-3 py-2">
                        <div className="text-[10px] uppercase text-muted-foreground">First Name</div>
                        <div className="font-medium text-foreground">{meta.firstName}</div>
                      </div>
                      <div className="rounded-lg border border-border px-3 py-2">
                        <div className="text-[10px] uppercase text-muted-foreground">Last Name</div>
                        <div className="font-medium text-foreground">{meta.lastName}</div>
                      </div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Birth Date</div>
                      <div className="font-medium text-foreground">
                        {meta.birthDate}
                        {patientAge !== null ? ` (${patientAge} yrs)` : ''}
                      </div>
                    </div>
                  </div>
                </div>

                <div>
                  <p className="mb-1.5 font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                    Case
                  </p>
                  <div className="space-y-1.5">
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Case ID</div>
                      <div className="font-mono text-foreground break-all">{meta.caseId}</div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="text-[10px] uppercase text-muted-foreground">Status</div>
                      <div className="font-medium text-foreground">{meta.status}</div>
                    </div>
                    <div className="rounded-lg border border-border px-3 py-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] uppercase text-muted-foreground">
                          Case Token
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            void navigator.clipboard?.writeText(meta.caseToken);
                            setCopiedToken(true);
                            setTimeout(() => setCopiedToken(false), 1500);
                          }}
                          className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                        >
                          <Copy className="h-3 w-3" />
                          {copiedToken ? 'Copied' : 'Copy'}
                        </button>
                      </div>
                      <div className="truncate font-mono text-foreground">{meta.caseToken}</div>
                    </div>
                  </div>
                </div>
              </div>

              <div className="flex flex-col items-center justify-start gap-2 rounded-xl border border-border bg-muted/20 p-3">
                <span className="text-[11px] font-medium text-muted-foreground">
                  App Pairing QR
                </span>
                {qrDataUrl ? (
                  <button
                    type="button"
                    onClick={() => setQrRevealed((v) => !v)}
                    aria-label={qrRevealed ? 'Hide QR code' : 'Reveal QR code'}
                    className="group relative h-36 w-36 overflow-hidden rounded-lg bg-white p-1.5 focus:outline-none focus:ring-2 focus:ring-primary/50"
                  >
                    <img
                      src={qrDataUrl}
                      alt="Case QR Code"
                      className={`h-full w-full select-none transition-all duration-200 ${qrRevealed ? 'blur-0' : 'blur-md scale-95 opacity-80'
                        }`}
                    />
                    {!qrRevealed ? (
                      <span className="absolute inset-0 flex items-center justify-center bg-black/25">
                        <span className="inline-flex items-center gap-1.5 rounded-full bg-background/95 px-2.5 py-1 text-[11px] font-medium text-foreground shadow-sm ring-1 ring-border">
                          <Eye className="h-3.5 w-3.5" />
                          Show QR
                        </span>
                      </span>
                    ) : null}
                  </button>
                ) : (
                  <div className="h-36 w-36 animate-pulse rounded-lg bg-muted" />
                )}
                {qrRevealed ? (
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => {
                        setQrRevealed(false);
                        setQrExpanded(false);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                    >
                      <EyeOff className="h-3 w-3" />
                      Hide QR
                    </button>
                    <button
                      type="button"
                      onClick={() => setQrExpanded(true)}
                      className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                    >
                      <Maximize2 className="h-3 w-3" />
                      Enlarge
                    </button>
                  </div>
                ) : null}
                <span className="text-center text-[10px] text-muted-foreground">
                  {qrRevealed
                    ? 'Scan in Wearables mobile app to link this case'
                    : 'Click to reveal QR code for pairing'}
                </span>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {caseModalOpen && qrRevealed && qrExpanded && qrDataUrl ? (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/75 p-4"
          onClick={() => setQrExpanded(false)}
        >
          <div
            className="surface-card flex flex-col items-center gap-3 p-6"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex w-full items-center justify-between gap-4">
              <span className="text-sm font-semibold text-foreground">App Pairing QR</span>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-8 w-8"
                onClick={() => setQrExpanded(false)}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
            <img
              src={qrDataUrl}
              alt="Enlarged Case QR Code"
              className="w-[min(78vw,78vh,460px)] aspect-square rounded-xl bg-white p-3"
            />
            <span className="text-xs text-muted-foreground">
              Scan in Wearables mobile app to link this case
            </span>
          </div>
        </div>
      ) : null}
    </>
  );
}
