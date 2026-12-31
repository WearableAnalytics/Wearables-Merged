# Web Frontend (`services/web`)

React + Vite app for clinicians, researchers, and admins.

## Routes

| Area | Route | What it does |
|---|---|---|
| Cases | `/`, `/cases/:caseId` | Case list, enrollment, QR onboarding links, notes |
| Patient Dashboard | `/cases/:caseId/dashboard` | ECharts telemetry views + link to Grafana |
| FHIR Diagnostics | `/admin/fhir-mappings` | Multi-pod mapper status, DLQ errors, LOINC search, `mapping.yaml` editor |
| API Access | `/researcher/api-access` | Scoped researcher tokens and export access |
| Dev Preview | `/dev/dashboard`, [`/dev/patient-overview`](patient-overview.md), `/dev/fhir-mappings` | Local mock views without backend login |

## Dashboard notes

- **Time windows:** `24h`, `7d`, `14d`, `30d`, `Custom` (applied explicitly via `Apply`), user-defined presets (`+`, persisted in `localStorage`), sliding window step controls (`‹`/`›`), `Latest`, and `Live` (event-driven SSE via `wearables-bff` lazy Kafka consumer)
- **Chart zoom:** `Ctrl+Scroll` to zoom (1s min span), drag to pan, double-click to reset, plus optional `Zoom controls` toggle
- **Session state:** Active tab, range, custom window, source filter, `Overlap/Compare`, `Full res`, and `Workout markers` stay persisted per browser tab via `sessionStorage`
- **Caching & performance:** Progressive 24h-first chunking with in-memory interval caching (`telemetryAdapter.ts`), adaptive Min-Max downsampling (`>48h`, SQL-backed in ClickHouse `db_lord` or BFF fallback), automatic high-res fetch when zooming into `<=48h`, and a `Full res` override toggle
- **Separate sources:** Each provider (`Garmin Connect`, `Oura Ring`, `Google Health`, `Health Connect`, `Apple Health`) keeps its own series, with an **Overlap/Compare** toggle and multi select sidebar filter
- **Device labels (`telemetryAdapter.ts`):** Maps app/package names to readable labels (`Garmin`, `Polar`, `Oura`, `Samsung Health`, or generic brand names). Built-in OS health stores (`com.android.healthconnect.*`, `com.apple.health.*`) show as `Phone`, and multiple origins under one hub are comma-separated (e.g. `Garmin, Phone`) above `via <Device> (<OS>)`
- **HRV split (`metricRegistry.ts`):** `HRV_RMSSD` (Oura, Garmin, Health Connect, Polar) and `HRV_SDNN` (Apple HealthKit/LOINC `80404-7`) are separate charts because the two formulas produce different value ranges
- **Sleep charts:** `Sleep Duration` supports `Stages` (stacked bars, or single-night donut + breakdown), `Schedule` (bedtime-to-wake bars across sources), and `Total` (hours per night); datasets without `SLEEP_STAGE` (e.g. OpenMHC) aggregate fragmented sleep segments per night with a `Nightly | Segments` toggle. `Sleep Stages` (`SLEEP_STAGE`) keeps all sessions in the selected range with a night switcher (`‹`/`›` + date/time range) when stage blocks have at least two distinct start times (`distinctStarts >= 2`)
- **Single readings & reference bands:** Metrics with a single reading in the selected window show as compact cards instead of empty charts; patient age is calculated from date of birth and adjusts age-dependent reference bands (e.g. Heart Rate, Resting HR, HRV, Respiratory Rate)
- **Workouts & Activities (`EXERCISE`):** Exercise sessions render in an expandable timeline card (`WorkoutTimelineCard.tsx`) with sport filters, dynamic KPI pills, and an embedded intraday mini-chart (Heart Rate default + dropdown for other overlapping metrics), excluded from downsampling in BFF/ClickHouse so short workouts stay intact. Apple Health 1-minute Exercise Ring ticks are split into `EXERCISE_MINUTES`. Toggleable **Workout markers** overlay sport icons on line charts and jump directly to the session in the Activity tab on click

## Local dev

```bash
cd services/web
npm install
npx vite
```

Open `http://localhost:5173/dev/dashboard` for the offline mock dashboard
