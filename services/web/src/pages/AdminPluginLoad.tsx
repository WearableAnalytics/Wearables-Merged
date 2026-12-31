import { useState } from 'react';
import { PageHeader } from '@/components/custom/PageHeader';
import { appRuntimeConfig } from '@/config/runtimeConfig';
import { useTheme } from '@/context/ThemeContext';
import { Choice } from '@/features/plugins/AnalysisPanel';

/** uids of the dashboards; grafana-proxy gives them to administrators only (GRAFANA_ADMIN_DASHBOARD_IDS) */
const VIEWS = [
  { key: 'plugin-load', label: 'Load and delay' },
  { key: 'platform-plugins', label: 'Services in detail' },
];
const PERIODS = [
  { key: 'now-1h', label: '1 hour' },
  { key: 'now-6h', label: '6 hours' },
  { key: 'now-24h', label: '1 day' },
  { key: 'now-7d', label: '7 days' },
];

/** How much the plugins compute and how fast. About the platform, not about patients. */
export function AdminPluginLoadPage() {
  const { isDark } = useTheme();
  const [view, setView] = useState(VIEWS[0].key);
  const [from, setFrom] = useState('now-6h');
  const url = `${appRuntimeConfig.grafanaProxyUrl}/embed?${new URLSearchParams({
    dashboardUid: view,
    from,
    to: 'now',
    refresh: '30s',
    theme: isDark ? 'dark' : 'light',
  }).toString()}`;

  return (
    <>
      <PageHeader
        title="Plugin load"
        description="How many results the plugins compute and how long they take. It holds no patient data and updates every 30 seconds."
      />
      <div className="mb-4 flex flex-wrap justify-between gap-3">
        <Choice label="View" options={VIEWS} value={view} onChange={setView} />
        <Choice label="Time range" options={PERIODS} value={from} onChange={setFrom} />
      </div>
      <iframe key={url} src={url} title="Load of the plugins" className="surface-card h-[calc(100dvh-19rem)] min-h-[36rem] w-full overflow-hidden" />
    </>
  );
}
