import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

afterEach(() => cleanup());

// What /runtime-config.js provides in the cluster.
Object.assign(window, { __APP_CONFIG__: { API_BASE_URL: '/api', GRAFANA_PROXY_URL: '/proxy' } });
