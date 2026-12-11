# Local synthetic dashboard benchmark

Install dependencies with npm ci here and in services/web. Install Chromium with
`npx playwright install chromium`, then run `npm test` and `npm run bench`.
Use `npm run bench -- --smoke` for one round with one browser client.

The runner builds the React case dashboard and uses a loopback HTTP fixture.
It compares 1, 7 and 30 days at two reading densities and with one or three
browser clients. The JSON report in results/ contains response and chart
readiness timings. The chart timing includes automation polling and animations.
