import {readFile, mkdir, writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';

const report = JSON.parse(await readFile(process.argv[2], 'utf8'));
if (!['local-synthetic','dev-synthetic','dev'].includes(report.mode) || !report.groups?.length) throw Error('Expected local benchmark report');
const datasource = {type:'grafana-testdata-datasource', uid:'benchmark-report'};
const panels = ['apiMs','chartMs'].map((metric, i) => {
  const csv = ['Scenario,Median returned readings,Median pulse readings,Runs without pulse,Timing samples,Median (ms),p95 (ms)'];
  for (const group of report.groups) {
    const stats = group[metric];
    const numbers = [group.days, group.workers, group.readings, group.pulseReadings ?? group.readings, group.emptySamples ?? 0];
    if (!numbers.every(Number.isFinite)) throw Error('Invalid benchmark group');
    csv.push([`${group.days}d / ${group.density === null ? "" : group.density + " per day / "}${group.workers} clients`,group.readings,group.pulseReadings ?? group.readings,group.emptySamples ?? 0,stats?.count ?? 0,stats?.p50.toFixed(1) ?? "",stats?.p95.toFixed(1) ?? ""].join(','));
  }
  return {id:i+1,type:'table',title:i?'Click to chart readiness':'Click to completed API response',
    datasource,gridPos:{x:0,y:i*12,w:24,h:12},targets:[{refId:'A',datasource,scenarioId:'csv_content',csvContent:csv.join('\n')}]};
});
const out = resolve(import.meta.dirname,'results/grafana');
await mkdir(out,{recursive:true});
await writeFile(resolve(out,'benchmark.json'),JSON.stringify({uid:'wearables-dashboard-benchmark',title:'Wearables dashboard benchmark · ' + report.mode,description:'Completed '+report.generatedAt,schemaVersion:39,panels}));
