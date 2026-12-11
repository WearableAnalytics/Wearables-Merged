import { createRoot } from 'react-dom/client';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import * as echarts from 'echarts';
import { ThemeProvider } from '../../services/web/src/context/ThemeContext';
import { CaseDashboardPage } from '../../services/web/src/features/dashboard/CaseDashboardPage';
import '../../services/web/src/styles/tailwind.css';

// Benchmark-only entry point. Production routing and authorization are untouched.
createRoot(document.getElementById('root')!).render(
  <ThemeProvider>
    <BrowserRouter>
      <Routes><Route path="/cases/:caseId" element={<CaseDashboardPage />} /></Routes>
    </BrowserRouter>
  </ThemeProvider>,
);

Object.assign(window, {
  benchmarkChartsReady: () => {
    if (document.body.textContent?.includes('Loading telemetry measurements') ||
        document.body.textContent?.includes('Loading patient dashboard')) return false;
    return [...document.querySelectorAll<HTMLElement>('[_echarts_instance_]')].some((node) => {
      const chart = echarts.getInstanceByDom(node);
      const series = chart?.getOption().series as Array<{ data?: unknown[] }> | undefined;
      return series?.some((entry) => entry.data?.length) && chart?.getZr().animation.isFinished();
    });
  },
});
