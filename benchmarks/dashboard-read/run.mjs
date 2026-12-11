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
const devUrl = process.env.BENCH_CASE_URL ? new URL(process.env.BENCH_CASE_URL) : null;
const devEnd = Date.parse(process.env.BENCH_END);
if (devUrl && (!/^\/cases\/[\w-]+\/dashboard\/?$/.test(devUrl.pathname) ||
    !process.env.BENCH_STORAGE_STATE || !Number.isFinite(devEnd))) {
  throw Error('Dev mode requires a dashboard case URL, BENCH_END and BENCH_STORAGE_STATE');
}
const rounds = smoke ? 1 : 3;
const days = [1, 7, 30];
const densities = devUrl ? [null] : smoke ? [144] : [144, 1440];
const concurrencyLevels = smoke ? [1] : [1, 3];
const samples = [];
const stamp = new Date().toISOString().replaceAll(':', '-');
const output = resolve(root, 'results', stamp);
await mkdir(output, { recursive: true });

if (!devUrl) await build({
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

async function waitForChart(page, days) {
  if (!devUrl) return page.waitForFunction(() => window.benchmarkChartsReady());
  await page.locator('[data-chart-metric="HEART_RATE"][data-telemetry-days="' + days + '"] svg path[stroke]:not([stroke="none"])').first().waitFor({state:'attached'});
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
}

const browser = await chromium.launch();
try {
  for (const density of densities) {
    const fixture = devUrl ? null : await startFixture(dist, density);
    try {
      for (const workers of concurrencyLevels) {
        const contexts = await concurrent(workers, () => browser.newContext({storageState: devUrl ? process.env.BENCH_STORAGE_STATE : undefined}));
        try {
          const pages = await Promise.all(contexts.map(async context => {
            const page = await context.newPage();
            if (devUrl) {
              await page.addInitScript(end => {
                const Original = Date;
                window.Date = new Proxy(Original, {
                  construct: (target, args) => Reflect.construct(target, args.length ? args : [end]),
                  apply: () => new Original(end).toString(),
                  get: (target, key) => key === 'now' ? () => end : Reflect.get(target, key),
                });
              }, devEnd);
            } else await page.route('**/*', route => route.request().url().startsWith(fixture.url + '/') ? route.continue() : route.abort());
            await page.goto(devUrl?.href ?? fixture.url + '/cases/' + CASE_ID);
            if (devUrl) {
              await page.getByRole('button', {name:'24h', exact:true}).waitFor();
            } else await waitForChart(page, 7);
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
                if (!response.ok()) throw Error('Telemetry HTTP ' + response.status());
                const {items} = await response.json();
                if (!Array.isArray(items)) throw Error('Invalid telemetry response');
                if (!devUrl && items.length !== daysToRead * density) throw Error('Unexpected reading count');
                const pulseReadings = devUrl
                  ? items.filter(item => /^(heart[-_ ]rate|hr)$/i.test(item.measurement)).length
                  : items.length;
                if (pulseReadings) await waitForChart(page, daysToRead);
                const timing = await page.evaluate(({url, pulseReadings}) => {
                  const entry = performance.getEntriesByName(url).at(-1);
                  return {apiMs:entry.responseEnd - window.benchStart, chartMs:pulseReadings ? performance.now() - window.benchStart : null};
                }, {url:response.url(), pulseReadings});
                return {days:daysToRead, density, workers, readings:items.length, pulseReadings, ...timing};
              })));
            }
          }
        } finally { await Promise.all(contexts.map(context => context.close())); }
      }
    } finally { await fixture?.close(); }
  }
} finally { await browser.close(); }
const groups = densities.flatMap(density => concurrencyLevels.flatMap(workers => days.map(days => {
  const rows = samples.filter(row => row.days === days && row.density === density && row.workers === workers);
  return {days, density, workers, readings:summarize(rows.map(row => row.readings)).p50, pulseReadings:summarize(rows.map(row => row.pulseReadings)).p50, emptySamples:rows.filter(row => !row.pulseReadings).length, apiMs:summarize(rows.map(row => row.apiMs)), chartMs:summarize(rows.map(row => row.chartMs).filter(Number.isFinite))};
})));
await writeFile(resolve(output, 'report.json'), JSON.stringify({mode:devUrl ? 'dev' : 'local-synthetic', generatedAt:new Date().toISOString(), groups, samples}, null, 2));
console.log(output);
