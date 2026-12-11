import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { resolve, dirname } from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';
import { startFixture, CASE_ID } from './fixture.mjs';
import { concurrent, summarize } from './stats.mjs';

const root = dirname(fileURLToPath(import.meta.url));
const web = resolve(root, '../../services/web');
const requireWeb = createRequire(resolve(web, 'package.json'));
const { build } = await import(requireWeb.resolve('vite'));
const tailwind = requireWeb('tailwindcss');
const autoprefixer = requireWeb('autoprefixer');
const tailwindConfig = requireWeb('tailwindcss/loadConfig')(resolve(web, 'tailwind.config.js'));
const dist = resolve(root, 'dist');

const smoke = process.argv.includes('--smoke');
const rounds = smoke ? 1 : 3;
const days = [1, 7, 30];
const densities = smoke ? [144] : [144, 1440];
const concurrencyLevels = smoke ? [1] : [1, 3];
const samples = [];
const stamp = new Date().toISOString().replaceAll(':', '-');
const output = resolve(root, 'results', stamp);
await mkdir(output, { recursive: true });

await build({
  configFile: false,
  root,
  logLevel: 'warn',
  resolve: {
    alias: Object.fromEntries([['@', resolve(web, 'src')], ...['react','react-dom','react-router-dom','echarts'].map(name => [name, resolve(web, 'node_modules', name)])]),
    dedupe: ['react', 'react-dom'],
  },
  esbuild: { jsx: 'automatic' },
  css: {
    postcss: {
      plugins: [
        tailwind({ ...tailwindConfig, content: [resolve(web, 'src/**/*.{ts,tsx}')] }),
        autoprefixer(),
      ],
    },
  },
  build: { outDir: dist, emptyOutDir: true },
});

const browser = await chromium.launch();
try {
  for (const density of densities) {
    const fixture = await startFixture(dist, density);
    try {
      for (const workers of concurrencyLevels) {
        const contexts = await concurrent(workers, () => browser.newContext());
        try {
          const pages = await Promise.all(contexts.map(async context => {
            const page = await context.newPage();
            await page.route('**/*', route => route.request().url().startsWith(fixture.url + '/') ? route.continue() : route.abort());
            await page.goto(fixture.url + '/cases/' + CASE_ID);
            await page.waitForFunction(() => window.benchmarkChartsReady());
            return page;
          }));
          for (let round = 0; round < rounds; round++) {
            for (const daysToRead of days) {
              samples.push(...await Promise.all(pages.map(async page => {
                const button = page.getByRole('button', {name: daysToRead === 1 ? '24h' : daysToRead + 'd', exact:true});
                await button.evaluate(el => el.addEventListener('click', () => { window.benchStart = performance.now(); }, {once:true}));
                const [response] = await Promise.all([
                  page.waitForResponse(r => r.url().includes('/telemetry?')),
                  button.click(),
                ]);
                const {items} = await response.json();
                if (items.length !== daysToRead * density) throw Error('Unexpected reading count');
                await page.waitForFunction(() => window.benchmarkChartsReady());
                const timing = await page.evaluate(url => {
                  const entry = performance.getEntriesByName(url).at(-1);
                  return {apiMs:entry.responseEnd - window.benchStart, chartMs:performance.now() - window.benchStart};
                }, response.url());
                return {days:daysToRead, density, workers, readings:items.length, ...timing};
              })));
            }
          }
        } finally { await Promise.all(contexts.map(context => context.close())); }
      }
    } finally { await fixture.close(); }
  }
} finally { await browser.close(); }
const groups = densities.flatMap(density => concurrencyLevels.flatMap(workers => days.map(days => {
  const rows = samples.filter(row => row.days === days && row.density === density && row.workers === workers);
  return {days, density, workers, readings:rows[0].readings, apiMs:summarize(rows.map(row => row.apiMs)), chartMs:summarize(rows.map(row => row.chartMs))};
})));
await writeFile(resolve(output, 'report.json'), JSON.stringify({mode:'local-synthetic', generatedAt:new Date().toISOString(), groups, samples}, null, 2));
console.log(output);
