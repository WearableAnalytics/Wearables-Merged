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
