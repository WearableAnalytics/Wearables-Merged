import {resolve} from "node:path";
import {fileURLToPath} from "node:url";

const hour = 3600000;
const day = 24 * hour;
const iso = ms => new Date(ms).toISOString();

export function seedBatch(end) {
  const start = end - 30 * day;
  const instantaneous = Array.from({length: 720}, (_, i) => ({
    type: 'HEART_RATE', unit: 'BEATS_PER_MINUTE',
    value: 70 + Math.round(12 * Math.sin(i / 17)), timestamp: iso(start + (i + 0.5) * hour),
  }));
  return {
    sourceName: 'Synthetic Benchmark Watch', sourcePlatform: 'generator',
    deviceInfo: {platform: 'iOS', deviceId: 'benchmark'},
    batchInfo: {collectionStart: iso(start), collectionEnd: iso(end), lastSendTime: null},
    timestamp: iso(end), totalStepsToday: null, measurements: {instantaneous, cumulative: [], duration: []},
  };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const end = Date.parse(process.env.BENCH_END);
  if (!Number.isFinite(end)) throw Error('Set BENCH_END to the UTC end of the observation window');
  console.log(JSON.stringify(seedBatch(end)));
}
