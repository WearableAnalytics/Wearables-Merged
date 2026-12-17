import { defineConfig, mergeConfig } from 'vitest/config';
import path from 'node:path';
import viteConfig from './vite.config';

export default defineConfig((env) =>
  mergeConfig(viteConfig(env), {
    resolve: {
      // The API fixtures the llm-worker tests check against its models: one contract for both sides.
      alias: { '@fixtures': path.resolve(__dirname, '../analytics/llm-worker/tests/fixtures/api') },
    },
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}'],
      restoreMocks: true,
    },
  }),
);
