import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FileCode2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  defaultApi,
  type AdminFhirMappingResponse,
  type FhirDryRunResponse,
  type FhirMappingVersionItem,
  type FhirMetricEntry,
  type LoincSearchResult,
} from '@/api/defaultApi';
import { PageHeader } from '@/components/custom/PageHeader';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { Button } from '@/components/ui/button';

type CategoryName = 'instantaneous' | 'cumulative' | 'duration';

interface DraftMetric extends FhirMetricEntry {
  category: CategoryName;
}

const REPO_MAPPING_PATH = 'services/backend/fhir-mapper-validator/config/mapping.yaml';
const GITHUB_EDIT_URL =
  'https://github.com/WearableAnalytics/Wearables-Merged/edit/main/services/backend/fhir-mapper-validator/config/mapping.yaml';

const CUSTOM_MEASUREMENT_SYSTEM = 'https://wearableanalytics.github.io/fhir/CodeSystem/measurement-types';

const CODE_SYSTEM_PRESETS = [
  { label: 'LOINC (http://loinc.org/)', value: 'http://loinc.org/' },
  {
    label: 'Wearables Custom (measurement-types)',
    value: CUSTOM_MEASUREMENT_SYSTEM,
  },
  { label: 'SNOMED CT (http://snomed.info/sct)', value: 'http://snomed.info/sct' },
] as const;

function keyToDisplayName(key: string): string {
  const cleaned = key.trim().replace(/[_-]+/g, ' ').trim();
  if (!cleaned) return '';
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1).toLowerCase();
}

function extractMissingMetricFromDlqError(
  error: string,
  preview?: string,
): { key: string; category: CategoryName } | null {
  const match = error.match(/Unsupported\s+codeCodingCodeZero\s+value:\s*([a-z0-9_-]+)/i);
  if (!match?.[1]) return null;
  const key = match[1].trim().toLowerCase().replace(/_/g, '-');
  let category: CategoryName = 'instantaneous';
  if (preview) {
    if (/"cumulative"\s*:\s*\[\s*\{/.test(preview)) {
      category = 'cumulative';
    } else if (/"duration"\s*:\s*\[\s*\{/.test(preview)) {
      category = 'duration';
    }
  }
  return { key, category };
}

const UNIT_PRESETS = [
  { label: '/min (beats or count per min)', value: '/min' },
  { label: '1 (count/score/boolean)', value: '1' },
  { label: 'ms (milliseconds)', value: 'ms' },
  { label: 's (seconds)', value: 's' },
  { label: 'min (minutes)', value: 'min' },
  { label: 'm (meters)', value: 'm' },
  { label: 'km (kilometers)', value: 'km' },
  { label: 'kcal (kilocalories)', value: 'kcal' },
  { label: 'kcal/d (kilocalories per day)', value: 'kcal/d' },
  { label: 'Cel (degrees Celsius)', value: 'Cel' },
  { label: '% (percent)', value: '%' },
  { label: 'mL/kg/min (VO2 max)', value: 'mL/kg/min' },
] as const;

const EMPTY_DRAFT: DraftMetric = {
  category: 'instantaneous',
  key: '',
  rawType: '',
  code: '',
  system: 'http://loinc.org/',
  display: '',
  text: '',
  canonicalUnit: '/min',
  valueSystem: 'http://unitsofmeasure.org',
};

const SAMPLE_DRY_RUN = JSON.stringify(
  {
    participantId: '01a1c042-683f-7566-a6ec-8a1a4b303cf6',
    deviceInfo: {
      platform: 'GoogleHealth',
      deviceId: 'cloud-connector:google-health',
      authorizationToken: 'dry-run',
    },
    sourceName: 'Google Health API',
    sourcePlatform: 'google-health',
    sourceId: 'google-health-cloud',
    measurements: {
      instantaneous: [
        {
          type: 'HEART_RATE',
          timestamp: '2026-12-10T09:00:00Z',
          value: 68,
          unit: 'count/min',
          sourceDeviceId: 'Pixel Watch 3',
        },
      ],
      cumulative: [],
      duration: [],
      waveforms: [],
    },
  },
  null,
  2,
);

function buildYamlPatchSnippet(drafts: DraftMetric[]): string {
  if (drafts.length === 0) return '';
  const byCategory = new Map<CategoryName, DraftMetric[]>();
  for (const item of drafts) {
    const list = byCategory.get(item.category) ?? [];
    list.push(item);
    byCategory.set(item.category, list);
  }

  const lines: string[] = [
    '# Patch for services/backend/fhir-mapper-validator/config/mapping.yaml',
    '# Add these entries under the matching measurement path and commit.',
    '',
  ];

  for (const [category, items] of byCategory.entries()) {
    lines.push(`# === measurements.${category} ===`);
    lines.push('# Under fieldName: codeCodingCodeZero -> map:');
    for (const m of items) {
      lines.push(`            - key: ${m.key}`);
      lines.push(`              value: "${m.code}"`);
    }
    lines.push('# Under fieldName: codeCodingSystemZero -> map:');
    for (const m of items) {
      lines.push(`            - key: "${m.code}"`);
      lines.push(`              value: "${m.system}"`);
    }
    lines.push('# Under fieldName: codeCodingDisplayZero -> map:');
    for (const m of items) {
      lines.push(`            - key: "${m.code}"`);
      lines.push(`              value: "${m.display}"`);
    }
    lines.push('# Under fieldName: codeText -> map:');
    for (const m of items) {
      lines.push(`            - key: "${m.code}"`);
      lines.push(`              value: "${m.text || m.display}"`);
    }
    lines.push('# Under fieldName: valueUnit -> map:');
    for (const m of items) {
      lines.push(`            - key: "${m.code}"`);
      lines.push(`              value: "${m.canonicalUnit}"`);
    }
    lines.push('# Under fieldName: valueSystem -> map (if unit not yet listed):');
    const seenUnits = new Set<string>();
    for (const m of items) {
      if (!m.canonicalUnit || seenUnits.has(m.canonicalUnit)) continue;
      seenUnits.add(m.canonicalUnit);
      lines.push(`            - key: "${m.canonicalUnit}"`);
      lines.push(`              value: "${m.valueSystem || 'http://unitsofmeasure.org'}"`);
    }
    lines.push('');
  }
  return lines.join('\n');
}

function downloadTextFile(filename: string, content: string) {
  const blob = new Blob([content], { type: 'text/yaml;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function applyDraftsToRawYaml(rawYaml: string, drafts: DraftMetric[]): string {
  if (!rawYaml || drafts.length === 0) return rawYaml;
  const byCategory = new Map<CategoryName, DraftMetric[]>();
  for (const d of drafts) {
    const list = byCategory.get(d.category) ?? [];
    list.push(d);
    byCategory.set(d.category, list);
  }

  const lines = rawYaml.split(/\r?\n/);
  let currentCategory: CategoryName | null = null;
  let currentField: string | null = null;
  let inMap = false;
  let mapIndent = -1;
  const existingKeys = new Set<string>();
  const out: string[] = [];

  const flushMapAdditions = () => {
    if (!inMap || !currentCategory || !currentField) return;
    const items = byCategory.get(currentCategory) ?? [];
    if (items.length === 0) return;

    const keyIndent = ' '.repeat(Math.max(0, mapIndent));
    const valIndent = ' '.repeat(Math.max(0, mapIndent + 2));
    for (const m of items) {
      let k = '';
      let v = '';
      if (currentField === 'codeCodingCodeZero') {
        k = m.key;
        v = m.code;
      } else if (currentField === 'codeCodingSystemZero') {
        k = m.code;
        v = m.system;
      } else if (currentField === 'codeCodingDisplayZero') {
        k = m.code;
        v = m.display;
      } else if (currentField === 'codeCodingCodeOne') {
        k = m.code;
        v = m.code;
      } else if (currentField === 'codeCodingSystemOne') {
        k = m.code;
        v = m.system;
      } else if (currentField === 'codeCodingDisplayOne') {
        k = m.code;
        v = m.display;
      } else if (currentField === 'codeText') {
        k = m.code;
        v = m.text || m.display;
      } else if (currentField === 'valueUnit') {
        k = m.code;
        v = m.canonicalUnit;
      } else if (currentField === 'valueSystem') {
        k = m.canonicalUnit;
        v = m.valueSystem || 'http://unitsofmeasure.org';
      } else {
        continue;
      }
      if (!k || existingKeys.has(k)) continue;
      existingKeys.add(k);
      out.push(`${keyIndent}- key: ${JSON.stringify(k)}`);
      out.push(`${valIndent}value: ${JSON.stringify(v)}`);
    }
  };

  for (const line of lines) {
    const pathMatch = line.match(/^\s*-\s*path:\s*measurements\.(instantaneous|cumulative|duration)\s*$/);
    if (pathMatch) {
      flushMapAdditions();
      inMap = false;
      currentField = null;
      currentCategory = pathMatch[1] as CategoryName;
      out.push(line);
      continue;
    }

    const fieldMatch = line.match(/^\s*-\s*fieldName:\s*([A-Za-z0-9_]+)\s*$/);
    if (fieldMatch) {
      flushMapAdditions();
      inMap = false;
      currentField = fieldMatch[1];
      existingKeys.clear();
      out.push(line);
      continue;
    }

    if (currentField && /^\s*map:\s*$/.test(line)) {
      inMap = true;
      mapIndent = -1;
      existingKeys.clear();
      out.push(line);
      continue;
    }

    if (inMap) {
      const trimmed = line.trim();
      if (trimmed !== '' && !trimmed.startsWith('#')) {
        const indent = line.search(/\S/);
        if (mapIndent === -1 && trimmed.startsWith('- key:')) {
          mapIndent = indent;
        }
        if (mapIndent !== -1 && indent < mapIndent) {
          flushMapAdditions();
          inMap = false;
          currentField = null;
        } else {
          const keyMatch = trimmed.match(/^-\s*key:\s*["']?([^"']+)["']?\s*$/);
          if (keyMatch) {
            existingKeys.add(keyMatch[1].trim());
          }
        }
      }
    }

    out.push(line);
  }
  flushMapAdditions();
  return out.join('\n');
}

export function AdminFhirMappingsPage() {
  const [data, setData] = useState<AdminFhirMappingResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<'all' | CategoryName>('all');

  const [draftForm, setDraftForm] = useState<DraftMetric>(EMPTY_DRAFT);
  const [customSystemMode, setCustomSystemMode] = useState(false);
  const [customUnitMode, setCustomUnitMode] = useState(false);
  const [drafts, setDrafts] = useState<DraftMetric[]>([]);
  const draftSectionRef = useRef<HTMLElement | null>(null);

  const [loincQuery, setLoincQuery] = useState('');
  const [loincResults, setLoincResults] = useState<LoincSearchResult[]>([]);
  const [loincLoading, setLoincLoading] = useState(false);
  const [loincError, setLoincError] = useState<string | null>(null);

  const [dryRunInput, setDryRunInput] = useState(SAMPLE_DRY_RUN);
  const [dryRunLoading, setDryRunLoading] = useState(false);
  const [dryRunResult, setDryRunResult] = useState<FhirDryRunResponse | null>(null);
  const [dryRunError, setDryRunError] = useState<string | null>(null);
  const [versions, setVersions] = useState<FhirMappingVersionItem[]>([]);
  const [versionsError, setVersionsError] = useState<string | null>(null);
  const [expandedVersionId, setExpandedVersionId] = useState<string | null>(null);

  const loadStatus = useCallback(async () => {
    setLoading(true);
    setError(null);
    setVersionsError(null);
    try {
      const res = await defaultApi.getAdminFhirMapping();
      setData(res);
      try {
        const versionRes = await defaultApi.getAdminFhirMappingVersions();
        setVersions(versionRes.versions);
      } catch (vErr) {
        setVersionsError(
          vErr instanceof Error ? vErr.message : 'Unable to load FHIR mapping version history.',
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load FHIR mapping status.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const allMetrics = useMemo(() => {
    const categories = data?.mapping?.categories ?? [];
    const rows: DraftMetric[] = [];
    for (const cat of categories) {
      const category = (cat.category as CategoryName) || 'instantaneous';
      for (const m of cat.metrics) {
        rows.push({ ...m, category });
      }
    }
    return rows;
  }, [data]);

  const filteredMetrics = useMemo(() => {
    const q = search.trim().toLowerCase();
    return allMetrics.filter((m) => {
      if (categoryFilter !== 'all' && m.category !== categoryFilter) return false;
      if (!q) return true;
      return (
        m.key.toLowerCase().includes(q) ||
        m.rawType.toLowerCase().includes(q) ||
        m.code.toLowerCase().includes(q) ||
        m.display.toLowerCase().includes(q) ||
        m.canonicalUnit.toLowerCase().includes(q)
      );
    });
  }, [allMetrics, categoryFilter, search]);

  const yamlSnippet = useMemo(() => buildYamlPatchSnippet(drafts), [drafts]);

  const handleAddDraft = () => {
    const key = draftForm.key.trim().toLowerCase().replace(/_/g, '-');
    const code = draftForm.code.trim();
    if (!key || !code || !draftForm.display.trim() || !draftForm.canonicalUnit.trim()) {
      toast.error('Please fill key, code, display, and canonical unit.');
      return;
    }
    const entry: DraftMetric = {
      ...draftForm,
      key,
      rawType: key.toUpperCase().replace(/-/g, '_'),
      code,
      text: draftForm.text.trim() || draftForm.display.trim(),
    };
    setDrafts((prev) => {
      const idx = prev.findIndex((x) => x.category === entry.category && x.key === entry.key);
      if (idx >= 0) {
        const next = [...prev];
        next[idx] = entry;
        return next;
      }
      return [...prev, entry];
    });
    setDraftForm({ ...EMPTY_DRAFT, category: draftForm.category });
    setCustomSystemMode(false);
    setCustomUnitMode(false);
    toast.success(`Added ${entry.rawType} to YAML draft.`);
  };

  const handleCopySnippet = async () => {
    if (!yamlSnippet) return;
    await navigator.clipboard.writeText(yamlSnippet);
    toast.success('YAML snippet copied to clipboard.');
  };

  const handleDownloadActiveYaml = () => {
    const raw = data?.mapping?.rawYaml;
    if (!raw) {
      toast.error('No active mapping.yaml loaded from mapper service.');
      return;
    }
    downloadTextFile('mapping.yaml', raw);
  };

  const handleRunDryRun = async () => {
    setDryRunLoading(true);
    setDryRunError(null);
    setDryRunResult(null);
    try {
      const res = await defaultApi.runFhirMappingDryRun(dryRunInput);
      setDryRunResult(res);
    } catch (err) {
      setDryRunError(err instanceof Error ? err.message : 'Dry-run failed.');
    } finally {
      setDryRunLoading(false);
    }
  };

  const recentErrors = data?.stats?.recentErrors ?? [];
  const recentWarnings = data?.stats?.recentWarnings ?? [];

  const [visibleErrorGroups, setVisibleErrorGroups] = useState(10);
  const [visibleWarningGroups, setVisibleWarningGroups] = useState(10);
  const [expandedErrorGroups, setExpandedErrorGroups] = useState<Record<string, boolean>>({});
  const [expandedWarningGroups, setExpandedWarningGroups] = useState<Record<string, boolean>>({});

  const groupedErrors = useMemo(() => {
    const map = new Map<string, { key: string; stage: string; error: string; items: typeof recentErrors }>();
    for (const rec of recentErrors) {
      const key = `${rec.stage}::${rec.error}`;
      const existing = map.get(key);
      if (existing) {
        existing.items.push(rec);
      } else {
        map.set(key, { key, stage: rec.stage, error: rec.error, items: [rec] });
      }
    }
    return Array.from(map.values());
  }, [recentErrors]);

  const groupedWarnings = useMemo(() => {
    const map = new Map<string, { key: string; logger: string; message: string; items: typeof recentWarnings }>();
    for (const rec of recentWarnings) {
      const key = `${rec.logger}::${rec.message}`;
      const existing = map.get(key);
      if (existing) {
        existing.items.push(rec);
      } else {
        map.set(key, { key, logger: rec.logger, message: rec.message, items: [rec] });
      }
    }
    return Array.from(map.values());
  }, [recentWarnings]);

  const handleDismissDiagnostic = async (kind: 'error' | 'warning', idOrIds?: string | string[]) => {
    const ids = (Array.isArray(idOrIds) ? idOrIds : idOrIds ? [idOrIds] : []).filter(Boolean);
    if (ids.length === 0) return;
    const idSet = new Set(ids);
    try {
      await defaultApi.dismissFhirDiagnostic(kind, ids);
      setData((prev) => {
        if (!prev?.stats) return prev;
        return {
          ...prev,
          stats: {
            ...prev.stats,
            recentErrors:
              kind === 'error'
                ? prev.stats.recentErrors.filter((item) => !item.id || !idSet.has(item.id))
                : prev.stats.recentErrors,
            recentWarnings:
              kind === 'warning'
                ? (prev.stats.recentWarnings ?? []).filter((item) => !item.id || !idSet.has(item.id))
                : prev.stats.recentWarnings,
          },
        };
      });
    } catch {
      toast.error('Failed to dismiss entry.');
    }
  };

  const handleClearDiagnostics = async (kind: 'error' | 'warning') => {
    try {
      await defaultApi.clearFhirDiagnostics(kind);
      setData((prev) => {
        if (!prev?.stats) return prev;
        return {
          ...prev,
          stats: {
            ...prev.stats,
            recentErrors: kind === 'error' ? [] : prev.stats.recentErrors,
            recentWarnings: kind === 'warning' ? [] : prev.stats.recentWarnings,
          },
        };
      });
      toast.success(kind === 'error' ? 'DLQ error list cleared.' : 'Warnings list cleared.');
    } catch {
      toast.error('Failed to clear diagnostics.');
    }
  };

  const handleSearchLoinc = async () => {
    const q = loincQuery.trim();
    if (q.length < 2) {
      setLoincResults([]);
      setLoincError('Please enter at least 2 characters');
      return;
    }
    setLoincLoading(true);
    setLoincError(null);
    try {
      const results = await defaultApi.searchLoincCodes(q);
      setLoincResults(results);
      if (results.length === 0) {
        setLoincError('No matching LOINC codes found. Use Wearables Custom if none exists.');
      }
    } catch (err) {
      setLoincError(err instanceof Error ? err.message : 'LOINC search failed.');
    } finally {
      setLoincLoading(false);
    }
  };

  const handleDraftFromError = (missing: { key: string; category: CategoryName }) => {
    const display = keyToDisplayName(missing.key);
    setDraftForm({
      ...EMPTY_DRAFT,
      category: missing.category,
      key: missing.key,
      rawType: missing.key.toUpperCase().replace(/-/g, '_'),
      code: missing.key,
      system: CUSTOM_MEASUREMENT_SYSTEM,
      display,
      text: display,
      canonicalUnit: '1',
    });
    setCustomSystemMode(false);
    setCustomUnitMode(false);
    draftSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    toast.success(`Loaded ${missing.key} into draft form.`);
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <PageHeader
          title="FHIR Mappings & Diagnostics"
          description="Active metrics from config/mapping.yaml, DLQ errors, payload testing and YAML export."
        />
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void loadStatus()} disabled={loading}>
            <RefreshCw className={`mr-2 h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {data?.mapping?.rawYaml ? (
            <Button variant="outline" size="sm" onClick={handleDownloadActiveYaml}>
              <Download className="mr-2 h-4 w-4" />
              Download active mapping.yaml
            </Button>
          ) : null}
        </div>
      </div>

      {error ? <StatusCallout tone="error" message={`Error loading mapper status: ${error}`} /> : null}

      {data && !data.online ? (
        <StatusCallout
          tone="warning"
          message={
            data.error ??
            'Mapper service is offline or MAPPER_ADMIN_URL is not configured. You can still draft metrics and export YAML below.'
          }
        />
      ) : null}

      {/* Summary Cards */}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <div className="rounded-xl border border-border bg-card p-4">
          <div className="text-xs text-muted-foreground">Mapper Status</div>
          <div className="mt-1 flex items-center gap-2 text-lg font-semibold">
            {data?.online ? (
              <>
                <CheckCircle2 className="h-5 w-5 text-emerald-500" />
                <span>Online</span>
              </>
            ) : (
              <>
                <AlertTriangle className="h-5 w-5 text-amber-500" />
                <span>Offline</span>
              </>
            )}
          </div>
          <div className="mt-1 truncate text-xs text-muted-foreground">
            {data?.mapping?.numericContract || '-'}
          </div>
        </div>

        <div className="rounded-xl border border-border bg-card p-4">
          <div className="text-xs text-muted-foreground">Active Metrics</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{allMetrics.length}</div>
          <div className="mt-1 truncate text-xs text-muted-foreground">
            {data?.mapping?.mappingPath || 'config/mapping.yaml'}
          </div>
        </div>

        <div className="rounded-xl border border-border bg-card p-4">
          <div className="text-xs text-muted-foreground">Mapped (since pod start)</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">
            {data?.stats?.mappedCount ?? '-'}
          </div>
          <div className="mt-1 truncate text-xs font-mono text-muted-foreground">
            {data?.mapping?.artifactVersion ? `sha256:${data.mapping.artifactVersion.slice(0, 12)}` : '-'}
          </div>
        </div>

        <div className="rounded-xl border border-border bg-card p-4">
          <div className="text-xs text-muted-foreground">DLQ Errors (since pod start)</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-rose-500">
            {data?.stats?.dlqCount ?? '-'}
          </div>
          <div className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
            <span>Validation fails: {data?.stats?.validationFailedCount ?? 0}</span>
            <span className="h-3 w-px bg-border" aria-hidden="true" />
            <span>Warnings: {data?.stats?.warningCount ?? 0}</span>
          </div>
        </div>
      </div>

      {/* Active Mappings Table */}
      <section className="rounded-xl border border-border bg-card p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold">Active Mappings</h2>
            <p className="text-xs text-muted-foreground">
              Click a metric to copy it into the draft form below.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter metric, code, unit..."
              className="rounded-md border border-input bg-background px-3 py-1.5 text-sm"
            />
            {(['all', 'instantaneous', 'cumulative', 'duration'] as const).map((cat) => (
              <Button
                key={cat}
                size="sm"
                variant={categoryFilter === cat ? 'default' : 'outline'}
                onClick={() => setCategoryFilter(cat)}
              >
                {cat}
              </Button>
            ))}
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border text-xs uppercase text-muted-foreground">
              <tr>
                <th className="py-2 pr-3">Raw Type</th>
                <th className="py-2 pr-3">Category</th>
                <th className="py-2 pr-3">Code</th>
                <th className="py-2 pr-3">Display</th>
                <th className="py-2 pr-3">Canonical Unit</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {filteredMetrics.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-muted-foreground">
                    {loading ? 'Loading active mappings...' : 'No matching metrics found.'}
                  </td>
                </tr>
              ) : (
                filteredMetrics.map((m) => (
                  <tr
                    key={`${m.category}:${m.key}`}
                    onClick={() => {
                      setDraftForm(m);
                      setCustomSystemMode(false);
                      setCustomUnitMode(false);
                    }}
                    className="cursor-pointer hover:bg-muted/40"
                  >
                    <td className="py-2 pr-3 font-mono text-xs font-medium">{m.rawType}</td>
                    <td className="py-2 pr-3 text-xs">{m.category}</td>
                    <td className="py-2 pr-3 font-mono text-xs">{m.code}</td>
                    <td className="py-2 pr-3 text-xs">{m.display}</td>
                    <td className="py-2 pr-3 font-mono text-xs">{m.canonicalUnit}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* GitOps Draft Builder & YAML Export */}
      <section ref={draftSectionRef} className="rounded-xl border border-border bg-card p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold">
              <FileCode2 className="h-4 w-4" />
              Metric Draft &amp; YAML Export
            </h2>
            <p className="text-xs text-muted-foreground">
              Draft new or updated metrics here and export the YAML for{' '}
              <code className="rounded bg-muted px-1 py-0.5">{REPO_MAPPING_PATH}</code> (stored in Git, not in a database).
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                void navigator.clipboard.writeText(REPO_MAPPING_PATH);
                toast.success('Repository path copied.');
              }}
            >
              <Copy className="mr-1.5 h-3.5 w-3.5" />
              Copy Path to mapping.yaml
            </Button>
            <Button size="sm" variant="outline" asChild>
              <a href={GITHUB_EDIT_URL} target="_blank" rel="noreferrer">
                <ExternalLink className="mr-1.5 h-3.5 w-3.5" />
                Edit on GitHub
              </a>
            </Button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <label className="space-y-1 text-xs">
            <span className="text-muted-foreground">Category</span>
            <select
              value={draftForm.category}
              onChange={(e) => setDraftForm((f) => ({ ...f, category: e.target.value as CategoryName }))}
              className="w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm"
            >
              <option value="instantaneous">instantaneous</option>
              <option value="cumulative">cumulative</option>
              <option value="duration">duration</option>
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="text-muted-foreground">Metric Key (kebab-case, e.g. heart-rate)</span>
            <input
              type="text"
              value={draftForm.key}
              onChange={(e) => {
                const newKey = e.target.value;
                setDraftForm((f) => {
                  const next = { ...f, key: newKey };
                  if (f.system === CUSTOM_MEASUREMENT_SYSTEM) {
                    const normalizedOldKey = f.key.trim().toLowerCase().replace(/_/g, '-');
                    const normalizedNewKey = newKey.trim().toLowerCase().replace(/_/g, '-');
                    if (!f.code || f.code === normalizedOldKey || f.code === f.key.trim()) {
                      next.code = normalizedNewKey;
                    }
                    const oldAutoDisplay = keyToDisplayName(f.key);
                    if (!f.display || f.display === oldAutoDisplay) {
                      next.display = keyToDisplayName(newKey);
                    }
                  }
                  return next;
                });
              }}
              placeholder="electrocardiogram"
              className="w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm font-mono"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="text-muted-foreground">FHIR/LOINC Code</span>
            <input
              type="text"
              value={draftForm.code}
              onChange={(e) => setDraftForm((f) => ({ ...f, code: e.target.value }))}
              placeholder="8867-4"
              className="w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm font-mono"
            />
          </label>
          <div className="space-y-1 text-xs">
            <span className="block text-muted-foreground">Code System</span>
            <select
              value={
                !customSystemMode && CODE_SYSTEM_PRESETS.some((p) => p.value === draftForm.system)
                  ? draftForm.system
                  : '__other__'
              }
              onChange={(e) => {
                const val = e.target.value;
                if (val === '__other__') {
                  setCustomSystemMode(true);
                } else {
                  setCustomSystemMode(false);
                  setDraftForm((f) => {
                    const next = { ...f, system: val };
                    if (val === CUSTOM_MEASUREMENT_SYSTEM) {
                      const normalizedKey = f.key.trim().toLowerCase().replace(/_/g, '-');
                      if (normalizedKey) {
                        if (!f.code) next.code = normalizedKey;
                        if (!f.display) next.display = keyToDisplayName(normalizedKey);
                      }
                    }
                    return next;
                  });
                }
              }}
              className="w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm"
            >
              {CODE_SYSTEM_PRESETS.map((preset) => (
                <option key={preset.value} value={preset.value}>
                  {preset.label}
                </option>
              ))}
              <option value="__other__">Other (custom URL)...</option>
            </select>
            {customSystemMode || !CODE_SYSTEM_PRESETS.some((p) => p.value === draftForm.system) ? (
              <input
                type="text"
                value={draftForm.system}
                onChange={(e) => setDraftForm((f) => ({ ...f, system: e.target.value }))}
                placeholder="https://example.org/fhir/CodeSystem/..."
                className="mt-1.5 w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm font-mono"
              />
            ) : null}
          </div>
          <label className="space-y-1 text-xs">
            <span className="text-muted-foreground">Display Name</span>
            <input
              type="text"
              value={draftForm.display}
              onChange={(e) => setDraftForm((f) => ({ ...f, display: e.target.value }))}
              placeholder="Heart rate"
              className="w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm"
            />
          </label>
          <div className="space-y-1 text-xs">
            <span className="block text-muted-foreground">Canonical Unit (UCUM)</span>
            <select
              value={
                !customUnitMode && UNIT_PRESETS.some((u) => u.value === draftForm.canonicalUnit)
                  ? draftForm.canonicalUnit
                  : '__other__'
              }
              onChange={(e) => {
                const val = e.target.value;
                if (val === '__other__') {
                  setCustomUnitMode(true);
                } else {
                  setCustomUnitMode(false);
                  setDraftForm((f) => ({ ...f, canonicalUnit: val }));
                }
              }}
              className="w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm"
            >
              {UNIT_PRESETS.map((unit) => (
                <option key={unit.value} value={unit.value}>
                  {unit.label}
                </option>
              ))}
              <option value="__other__">Other (custom UCUM)...</option>
            </select>
            {customUnitMode || !UNIT_PRESETS.some((u) => u.value === draftForm.canonicalUnit) ? (
              <input
                type="text"
                value={draftForm.canonicalUnit}
                onChange={(e) => setDraftForm((f) => ({ ...f, canonicalUnit: e.target.value }))}
                placeholder="e.g. mm[Hg], kg, L/min"
                className="mt-1.5 w-full rounded-md border border-input bg-background px-2.5 py-1.5 text-sm font-mono"
              />
            ) : null}
          </div>
        </div>

        {/* Live LOINC Lookup */}
        <div className="rounded-lg border border-border/80 bg-muted/20 p-3 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={loincQuery}
              onChange={(e) => setLoincQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void handleSearchLoinc();
                }
              }}
              placeholder="Search LOINC code (e.g. heart rate, steps, oxygen, sleep)..."
              className="flex-1 min-w-[220px] rounded-md border border-input bg-background px-2.5 py-1.5 text-xs"
            />
            <Button size="sm" variant="outline" onClick={() => void handleSearchLoinc()} disabled={loincLoading}>
              <Search className="mr-1.5 h-3.5 w-3.5" />
              {loincLoading ? 'Searching...' : 'Search LOINC'}
            </Button>
          </div>
          {loincError ? <p className="text-xs text-muted-foreground">{loincError}</p> : null}
          {loincResults.length > 0 ? (
            <div className="max-h-40 overflow-y-auto divide-y divide-border/60 rounded-md border border-border bg-background">
              {loincResults.map((item) => (
                <button
                  key={item.code}
                  type="button"
                  onClick={() => {
                    setCustomSystemMode(false);
                    setDraftForm((f) => ({
                      ...f,
                      system: 'http://loinc.org/',
                      code: item.code,
                      display: item.display || item.component,
                      key: (item.component || item.display)
                        .toLowerCase()
                        .replace(/[^a-z0-9]+/g, '-')
                        .replace(/^-|-$/g, ''),
                    }));
                    setLoincResults([]);
                  }}
                  className="flex w-full items-center justify-between gap-3 px-2.5 py-1.5 text-left text-xs hover:bg-muted/60"
                >
                  <span className="truncate text-foreground">{item.display || item.component}</span>
                  <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                    {item.code}
                  </span>
                </button>
              ))}
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={handleAddDraft}>
            <Plus className="mr-1.5 h-4 w-4" />
            Add/Update Draft
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setDraftForm(EMPTY_DRAFT);
              setCustomSystemMode(false);
              setCustomUnitMode(false);
            }}
          >
            New/Clear Form
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => void handleCopySnippet()}
            disabled={drafts.length === 0}
          >
            <Copy className="mr-1.5 h-4 w-4" />
            Copy YAML Snippet
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => downloadTextFile('mapping-patch.yaml', yamlSnippet)}
            disabled={drafts.length === 0}
          >
            <Download className="mr-1.5 h-4 w-4" />
            Export YAML Snippet
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              downloadTextFile('mapping.yaml', applyDraftsToRawYaml(data!.mapping!.rawYaml, drafts))
            }
            disabled={drafts.length === 0 || !data?.mapping?.rawYaml}
          >
            <Download className="mr-1.5 h-4 w-4" />
            Export Full mapping.yaml
          </Button>
          {drafts.length > 0 ? (
            <Button size="sm" variant="ghost" onClick={() => setDrafts([])}>
              <Trash2 className="mr-1.5 h-4 w-4" />
              Clear Drafts ({drafts.length})
            </Button>
          ) : null}
        </div>

        {yamlSnippet ? (
          <pre className="max-h-72 overflow-auto rounded-lg border border-border bg-muted/40 p-3 text-xs font-mono">
            {yamlSnippet}
          </pre>
        ) : null}
      </section>

      {/* Recent DLQ Errors */}
      <section className="rounded-xl border border-border bg-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold">
            Recent DLQ Errors ({groupedErrors.length} groups, {recentErrors.length} total)
          </h2>
          {recentErrors.length > 0 ? (
            <Button size="sm" variant="ghost" onClick={() => void handleClearDiagnostics('error')}>
              <Trash2 className="mr-1.5 h-3.5 w-3.5" />
              Clear all
            </Button>
          ) : null}
        </div>
        {groupedErrors.length === 0 ? (
          <p className="text-sm text-muted-foreground">No DLQ mapping errors recorded since pod startup.</p>
        ) : (
          <div className="space-y-2">
            {groupedErrors.slice(0, visibleErrorGroups).map((group) => {
              const latest = group.items[0];
              const missingMetric = extractMissingMetricFromDlqError(group.error, latest.preview);
              const isExpanded = Boolean(expandedErrorGroups[group.key]);
              const groupIds = group.items.map((item) => item.id).filter((id): id is string => Boolean(id));
              return (
                <div key={group.key} className="rounded-lg border border-border/80 bg-muted/30 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-rose-500/15 px-2 py-0.5 font-mono font-semibold text-rose-600 dark:text-rose-400">
                        {group.stage}
                      </span>
                      {group.items.length > 1 ? (
                        <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] font-semibold text-foreground">
                          ×{group.items.length}
                        </span>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-2">
                      {missingMetric ? (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-6 px-2 text-xs"
                          onClick={() => handleDraftFromError(missingMetric)}
                        >
                          <Plus className="mr-1 h-3 w-3" />
                          Create Draft
                        </Button>
                      ) : null}
                      <span className="font-mono text-muted-foreground">{latest.timestamp}</span>
                      {groupIds.length > 0 ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-xs"
                          onClick={() => void handleDismissDiagnostic('error', groupIds)}
                          title="Acknowledge and hide group"
                        >
                          <Check className="h-3.5 w-3.5" />
                        </Button>
                      ) : null}
                    </div>
                  </div>
                  <div className="mt-1.5 font-mono text-foreground">{group.error}</div>
                  {latest.preview ? (
                    <pre className="mt-1.5 whitespace-pre-wrap break-all font-mono text-[11px] text-muted-foreground">
                      {latest.preview}
                    </pre>
                  ) : null}
                  {group.items.length > 1 ? (
                    <div className="mt-2">
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedErrorGroups((prev) => ({ ...prev, [group.key]: !prev[group.key] }))
                        }
                        className="text-[11px] font-medium text-primary hover:underline"
                      >
                        {isExpanded
                          ? `Hide ${group.items.length - 1} older occurrences`
                          : `Show ${group.items.length - 1} older occurrences`}
                      </button>
                      {isExpanded ? (
                        <div className="mt-2 space-y-1.5 border-l-2 border-border pl-3">
                          {group.items.slice(1, 20).map((item, idx) => (
                            <div key={item.id ?? `${item.timestamp}-${idx}`} className="text-[11px]">
                              <div className="font-mono text-muted-foreground">{item.timestamp}</div>
                              {item.preview ? (
                                <pre className="whitespace-pre-wrap break-all font-mono text-muted-foreground/80">
                                  {item.preview}
                                </pre>
                              ) : null}
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            })}
            {groupedErrors.length > visibleErrorGroups ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => setVisibleErrorGroups((n) => n + 10)}
              >
                Show 10 more ({groupedErrors.length - visibleErrorGroups} remaining)
              </Button>
            ) : null}
          </div>
        )}
      </section>

      {/* Recent Warnings */}
      <section className="rounded-xl border border-border bg-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold">
            Recent Warnings ({groupedWarnings.length} groups, {recentWarnings.length} total)
          </h2>
          {recentWarnings.length > 0 ? (
            <Button size="sm" variant="ghost" onClick={() => void handleClearDiagnostics('warning')}>
              <Trash2 className="mr-1.5 h-3.5 w-3.5" />
              Clear all
            </Button>
          ) : null}
        </div>
        {groupedWarnings.length === 0 ? (
          <p className="text-sm text-muted-foreground">No warnings recorded since pod startup.</p>
        ) : (
          <div className="space-y-2">
            {groupedWarnings.slice(0, visibleWarningGroups).map((group) => {
              const latest = group.items[0];
              const isExpanded = Boolean(expandedWarningGroups[group.key]);
              const groupIds = group.items.map((item) => item.id).filter((id): id is string => Boolean(id));
              return (
                <div key={group.key} className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-amber-500/15 px-2 py-0.5 font-mono font-semibold text-amber-600 dark:text-amber-400">
                        {group.logger}
                      </span>
                      {group.items.length > 1 ? (
                        <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] font-semibold text-foreground">
                          ×{group.items.length}
                        </span>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-muted-foreground">{latest.timestamp}</span>
                      {groupIds.length > 0 ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-xs"
                          onClick={() => void handleDismissDiagnostic('warning', groupIds)}
                          title="Acknowledge and hide group"
                        >
                          <Check className="h-3.5 w-3.5" />
                        </Button>
                      ) : null}
                    </div>
                  </div>
                  <div className="mt-1.5 whitespace-pre-wrap break-all font-mono text-foreground">{group.message}</div>
                  {group.items.length > 1 ? (
                    <div className="mt-2">
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedWarningGroups((prev) => ({ ...prev, [group.key]: !prev[group.key] }))
                        }
                        className="text-[11px] font-medium text-primary hover:underline"
                      >
                        {isExpanded
                          ? `Hide ${group.items.length - 1} older occurrences`
                          : `Show ${group.items.length - 1} older occurrences`}
                      </button>
                      {isExpanded ? (
                        <div className="mt-2 space-y-1 border-l-2 border-amber-500/30 pl-3 font-mono text-[11px] text-muted-foreground">
                          {group.items.slice(1, 20).map((item, idx) => (
                            <div key={item.id ?? `${item.timestamp}-${idx}`}>{item.timestamp}</div>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            })}
            {groupedWarnings.length > visibleWarningGroups ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => setVisibleWarningGroups((n) => n + 10)}
              >
                Show 10 more ({groupedWarnings.length - visibleWarningGroups} remaining)
              </Button>
            ) : null}
          </div>
        )}
      </section>

      {/* Tester */}
      <section className="rounded-xl border border-border bg-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold">Payload Tester</h2>
            <p className="text-xs text-muted-foreground">
              Test a raw JSON payload against the mapper without publishing to Kafka.
            </p>
          </div>
          <Button size="sm" onClick={() => void handleRunDryRun()} disabled={dryRunLoading || !data?.online}>
            <Play className="mr-1.5 h-4 w-4" />
            {dryRunLoading ? 'Testing...' : 'Test Payload'}
          </Button>
        </div>

        <textarea
          value={dryRunInput}
          onChange={(e) => setDryRunInput(e.target.value)}
          rows={10}
          className="w-full rounded-lg border border-input bg-background p-3 font-mono text-xs"
        />

        {dryRunError ? <StatusCallout tone="error" message={`Payload test error: ${dryRunError}`} /> : null}
        {dryRunResult ? (
          <div
            className={`rounded-lg border p-3 text-xs ${
              dryRunResult.ok
                ? 'border-emerald-500/40 bg-emerald-500/10'
                : 'border-rose-500/40 bg-rose-500/10'
            }`}
          >
            <div className="font-semibold">
              {dryRunResult.ok ? 'Valid (Line Protocol Output)' : 'Rejected (DLQ Output)'}
            </div>
            <pre className="mt-1.5 max-h-56 overflow-auto font-mono whitespace-pre-wrap">{dryRunResult.result}</pre>
          </div>
        ) : null}
      </section>

      {/* Immutable DB Version History */}
      <section className="rounded-xl border border-border bg-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold">Version History (Database)</h2>
            <p className="text-xs text-muted-foreground">
              Git remains the Single Source of Truth. Each deployed mapping.yaml content hash is stored immutably in Postgres.
            </p>
          </div>
          {data?.mapping?.mappingContentHash ? (
            <span
              title={data.mapping.mappingContentHash}
              className="rounded-md border border-border bg-muted/40 px-2.5 py-1 font-mono text-[11px] text-muted-foreground"
            >
              Active: {data.mapping.mappingContentHash.slice(0, 19)}…
            </span>
          ) : null}
        </div>

        {versionsError ? <StatusCallout tone="warning" message={versionsError} /> : null}

        {versions.length === 0 && !versionsError ? (
          <p className="text-xs text-muted-foreground">
            No persisted mapping versions found in the database yet.
          </p>
        ) : (
          <div className="space-y-2">
            {versions.map((ver) => {
              const isExpanded = expandedVersionId === ver.id;
              const shortHash = ver.version.length > 23 ? `${ver.version.slice(0, 23)}…` : ver.version;
              return (
                <div
                  key={ver.id}
                  className="rounded-lg border border-border bg-background/60 p-3 text-xs space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      {ver.imageVersion ? (
                        <span className="rounded-md border border-border bg-muted/50 px-1.5 py-0.5 font-mono text-[11px] font-medium text-foreground">
                          v{ver.imageVersion}
                        </span>
                      ) : null}
                      <span className="font-mono font-medium text-foreground" title={ver.version}>
                        {shortHash}
                      </span>
                      {ver.isActive ? (
                        <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                          Active
                        </span>
                      ) : null}
                      <span className="text-muted-foreground">
                        {ver.metricCount} metrics
                      </span>
                      {ver.syncedAt ? (
                        <span className="text-muted-foreground">
                          · Synced {new Date(ver.syncedAt).toLocaleString()}
                        </span>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {ver.rawYaml ? (
                        <>
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-7 px-2 text-xs"
                            onClick={() =>
                              setExpandedVersionId((cur) => (cur === ver.id ? null : ver.id))
                            }
                          >
                            <FileCode2 className="mr-1 h-3.5 w-3.5" />
                            {isExpanded ? 'Hide YAML' : 'View YAML'}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-7 px-2 text-xs"
                            onClick={() =>
                              downloadTextFile(
                                `mapping-${ver.version.replace(/[^a-z0-9]/gi, '_').slice(0, 20)}.yaml`,
                                ver.rawYaml,
                              )
                            }
                          >
                            <Download className="h-3.5 w-3.5" />
                          </Button>
                        </>
                      ) : null}
                    </div>
                  </div>
                  {isExpanded && ver.rawYaml ? (
                    <pre className="max-h-72 overflow-auto rounded-md border border-border bg-muted/30 p-3 font-mono text-[11px] whitespace-pre">
                      {ver.rawYaml}
                    </pre>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
