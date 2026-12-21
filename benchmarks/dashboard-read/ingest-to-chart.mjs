import {chromium} from 'playwright';
import {performance} from 'node:perf_hooks';
import {seedBatch} from './seed.mjs';

const {BENCH_CASE_URL, BENCH_STORAGE_STATE} = process.env;
if (!BENCH_CASE_URL || !BENCH_STORAGE_STATE) throw Error('Set BENCH_CASE_URL and BENCH_STORAGE_STATE');
const url = new URL(BENCH_CASE_URL);
const match = url.pathname.match(/^\/cases\/([\w-]+)\/dashboard\/?$/);
if (!match || (url.protocol !== 'https:' && url.hostname !== 'localhost' && url.hostname !== '127.0.0.1')) {
  throw Error('Expected an HTTPS dashboard case URL or a loopback test URL');
}

const browser = await chromium.launch();
try {
  const context = await browser.newContext({storageState: BENCH_STORAGE_STATE});
  async function get(path) {
    const response = await context.request.get(new URL(path, url).href, {maxRedirects:0, timeout:10000});
    if (!response.ok()) throw Error('Portal API status ' + response.status());
    return response.json();
  }

  const casePath = '/api/cases/' + match[1];
  const record = await get(casePath);
  const patient = await get('/api/patients/' + encodeURIComponent(record.patientId));
  if (record.caseId !== match[1] || !record.caseToken ||
      patient.firstName !== 'Synthetic' || patient.lastName !== 'Benchmark') {
    throw Error('Use the dedicated Synthetic Benchmark case');
  }

  const timestamp = new Date();
  const batch = seedBatch(timestamp.getTime());
  const reading = {...batch.measurements.instantaneous.at(-1), timestamp:timestamp.toISOString()};
  batch.measurements.instantaneous = [reading];
  batch.batchInfo.collectionStart = reading.timestamp;
  const currentWindow = new URLSearchParams({
    start: new Date(timestamp.getTime() - 7 * 86400000).toISOString(),
    end: timestamp.toISOString(),
  });
  const baseline = await get(casePath + '/telemetry?' + currentWindow);
  if (!Array.isArray(baseline.items) || baseline.items.length) {
    throw Error('Use a fresh synthetic case with no readings in its current dashboard window');
  }

  const telemetryPath = casePath + '/telemetry?' + new URLSearchParams({
    start:new Date(timestamp.getTime()-1000).toISOString(),
    end:new Date(timestamp.getTime()+1000).toISOString(),
  });
  const found = ({items}) => items.some(item =>
    /^(heart[-_ ]rate|hr)$/i.test(item.measurement) && Date.parse(item.timestamp) === timestamp.getTime() &&
    Number(item.value ?? item.fields?.value) === reading.value);
  if (found(await get(telemetryPath))) throw Error('Timestamp already exists');

  const started = performance.now();
  const response = await context.request.post(new URL('/import/ingest', url).href, {
    headers:{Authorization:'Bearer ' + record.caseToken},
    data:batch,
    maxRedirects:0,
    timeout:10000,
  });
  if (!response.ok()) throw Error('Import status ' + response.status());
  const acceptedMs = performance.now() - started;
  while (!(found(await get(telemetryPath)))) {
    if (performance.now() - started > 60000) throw Error('Reading did not become queryable within 60 seconds');
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  const queryableMs = performance.now() - started;
  const page = await context.newPage();
  await page.goto(url.href);
  await page.locator('[data-chart-metric="HEART_RATE"] svg path[stroke]:not([stroke="none"])[fill="none"]').first().waitFor({state:'visible'});
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  console.log(JSON.stringify({acceptedMs, queryableMs, dashboardVisibleMs:performance.now()-started, pollIntervalMs:500}));
} finally {
  await browser.close();
}
