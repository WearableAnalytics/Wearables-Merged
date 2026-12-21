# Local synthetic dashboard benchmark

Install dependencies with npm ci here and in services/web. Install Chromium with
`npx playwright install chromium`, then run `npm test` and `npm run bench`.
Use `npm run bench -- --smoke` for one round with one browser client.

The runner builds the React case dashboard and uses a loopback HTTP fixture.
It compares 1, 7 and 30 days at two reading densities and with one or three
browser clients. The JSON report in results/ contains response and chart
readiness timings. The chart timing includes automation polling and animations.

Generate the Grafana snapshot with `node grafana.mjs results/<run>/report.json`.
Start it with `docker compose -p wearables-read -f grafana/compose.yml up -d`.
Open http://localhost:13000/d/wearables-dashboard-benchmark. Regenerate the
snapshot after each run. Both tables use the recorded JSON summary.

For the shared dev service, use a dedicated synthetic case with one heart-rate
reading per hour for the 30 days ending at BENCH_END. Deploy the chart attributes
from this branch. Provide BENCH_CASE_URL (full /cases/<id>/dashboard URL),
BENCH_END (UTC ISO timestamp), and BENCH_STORAGE_STATE (local Playwright login
state file outside the repository), then run npm run bench. Dev mode reads the
case through the portal with that session. Approved cases with irregular sampling
are supported. The report shows median returned and pulse reading counts, plus
runs without pulse data. Such runs contribute API timings and have no chart timing.
Generate the synthetic ingest payload with `BENCH_END=2026-12-01T00:00:00Z node seed.mjs`
and submit it once via the normal /import/ingest flow for that synthetic case.

### Experimental method

The browser benchmark follows the client perspective described in
[Quality of Cloud Services: Expect the Unexpected](https://dbermbach.github.io/publications/2017-ic.pdf).
The workload varies the selected date range, readings per day, and concurrent
browser clients. Keep the application build, browser, test host, and fixture
constant within a comparison. The synthetic workload controls volume and is
useful as a baseline for irregular readings from an approved dev case.
Record the commit, browser version, host details, workload, and run time when
comparing reports. Repeat complete runs to estimate run-to-run variation.
The small per-scenario sample count makes p95 exploratory.

The db-lord manual telemetry performance test also records direct storage
repository timings for 1, 7, and 30-day windows. It uses a fixed first-page size
of 50 and reports whether further records exist. These timings include InfluxDB
access and repository conversion. The synthetic seed spans about nine days,
so the 30-day window tests a wider search interval over the same fixture.

### Upload-to-dashboard timing

With the same BENCH_CASE_URL and BENCH_STORAGE_STATE, run
`node ingest-to-chart.mjs` against a dedicated **Synthetic Benchmark** patient
case. The script uploads one new synthetic heart-rate reading, polls the
telemetry API every 500 ms for that reading, and opens the case dashboard
to measure when the heart-rate chart is visible. Use a fresh case to tie the
initial chart to the uploaded reading. The report includes client-side polling
and page navigation time. Each run writes one reading to the target case.
