import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve, extname, sep} from 'node:path';

export const CASE_ID = '01800000-0000-7000-8000-000000000001';
const patientId = '01800000-0000-7000-8000-000000000002';

export function measurements(start, end, density) {
  const count = Math.round((end - start) / 86400000 * density);
  return Array.from({length: count}, (_, index) => ({
    timestamp: new Date(start + index * (end - start) / count).toISOString(),
    measurement: 'heart-rate',
    value: 70 + Math.round(12 * Math.sin(index / 17)),
    tags: {'source-key': 'synthetic-watch', valueUnit: 'bpm'},
  }));
}

export async function startFixture(dist, density) {
  const root = resolve(dist);
  const server = createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://localhost');
      const path = '/api/cases/' + CASE_ID;
      let data;
      if (url.pathname === path + '/telemetry') {
        const start = Date.parse(url.searchParams.get('start'));
        const end = Date.parse(url.searchParams.get('end'));
        if (!(end > start) || end - start > 31 * 86400000) return res.writeHead(400).end();
        data = {items: measurements(start, end, density)};
      } else if (url.pathname === path) {
        data = {caseId: CASE_ID, patientId, status: 'ONGOING'};
      } else if (url.pathname === '/api/patients/' + patientId) {
        data = {patientId, firstName: 'Synthetic', lastName: 'Benchmark'};
      } else if (url.pathname.startsWith('/api/')) {
        return res.writeHead(404).end();
      } else {
        const file = resolve(root, url.pathname.startsWith('/assets/') ? '.' + url.pathname : 'index.html');
        if (!file.startsWith(root + sep)) return res.writeHead(404).end();
        const types = {'.js':'text/javascript', '.css':'text/css', '.html':'text/html'};
        const content = await readFile(file);
        return res.writeHead(200, {'Content-Type': types[extname(file)]}).end(content);
      }
      res.writeHead(200, {'Content-Type':'application/json', 'Cache-Control':'no-store'}).end(JSON.stringify(data));
    } catch {
      res.writeHead(500).end();
    }
  });
  await new Promise((ok, fail) => server.once('error', fail).listen(0, '127.0.0.1', ok));
  return {
    url: 'http://127.0.0.1:' + server.address().port,
    close: () => new Promise(ok => { server.close(ok); server.closeAllConnections(); }),
  };
}
