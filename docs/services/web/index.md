# Web Frontend (`services/web`)

React + Vite app for clinicians, researchers, and admins.

## Routes

| Area | Route | What it does |
|---|---|---|
| Cases | `/`, `/cases/:caseId` | Case list, enrollment, QR onboarding links, notes |
| Patient Dashboard | `/cases/:caseId/dashboard` | ECharts telemetry views + link to Grafana |
| FHIR Diagnostics | `/admin/fhir-mappings` | Multi-pod mapper status, DLQ errors, LOINC search, `mapping.yaml` editor |
| API Access | `/researcher/api-access` | Scoped researcher tokens and export access |
| Dev Preview | `/dev/dashboard`, `/dev/fhir-mappings` | Local mock views without backend login |

## Dashboard notes

- **Time windows:** `24h`, `7d`, `14d`, `30d`, `Custom`, plus `Latest` (jumps to the newest data point)
- **Separate sources:** Each provider (`Garmin Connect`, `Oura Ring`, `Google Health`, `Health Connect`, `Apple Health`) keeps its own series, with an **Overlap / Compare** toggle and sidebar filter
- **Device labels (`telemetryAdapter.ts`):** Maps app/package names to readable labels (`Garmin`, `Polar`, `Oura`, `Samsung Health`, or generic brand names). Built-in OS health stores (`com.android.healthconnect.*`, `com.apple.health.*`) show as `Phone`, and multiple origins under one hub are comma-separated (e.g. `Garmin, Phone`) above `via <Device> (<OS>)`
- **HRV split (`metricRegistry.ts`):** `HRV_RMSSD` (Oura, Garmin, Health Connect, Polar) and `HRV_SDNN` (Apple HealthKit / LOINC `80404-7`) are separate charts because the two formulas produce different value ranges
- **Sleep hypnogram:** `SLEEP_STAGE` is only built when stage blocks have at least two distinct start times (`distinctStarts >= 2`), so summary-only nights stay as normal stage totals

## Local dev

```bash
cd services/web
npm install
npx vite
```

Open `http://localhost:5173/dev/dashboard` for the offline mock dashboard
