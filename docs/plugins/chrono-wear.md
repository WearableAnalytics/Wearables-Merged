---
hide:
  - toc
---

# chrono-wear

Circadian rhythm analysis of wearable data. Based on WATCH (Wearable-Based Analytical Tracking of Circadian Health), the Bachelor's thesis of **Linus Gustafsson** (advisor: Elias Grünewald).
Code: [WearableAnalytics/chrono-wear](https://github.com/WearableAnalytics/chrono-wear) (private repository).

## What it answers

| Analysis | Question |
|---|---|
| Cosinor | What are mesor, amplitude and acrophase, and how well does the model fit (R²)? |
| Wavelet | How much of the variation follows a rhythm of about one day? |
| IS/IV | How stable is the rhythm between days, and how fragmented within a day? |

- Runs on heart rate, steps and distance
- Windows cover 3 to 7 days, computed once per hour with data
- Checks every hour whether data still arrives

## Architecture

<div class="arch-widget" data-wearables-arch data-arch-set="chrono-wear">
  <div class="arch-toolbar">
    <span class="arch-toolbar-label">Grey exists already, colour is new. Click a box for details.</span>
    <button type="button" class="arch-expand-btn" data-arch-fullscreen aria-label="Toggle fullscreen diagram">⤢ Fullscreen</button>
  </div>

  <div class="arch-canvas-wrap" data-arch-svg="../../assets/arch-plugin-chrono-wear.svg"></div>

  <div class="arch-inspector" aria-live="polite"></div>
</div>

## How data flows

1. ZEIT reads measurements from `wearables-telemetry-v1`
2. It writes results, warnings and status to `wearables-derived-v1`
3. ClickHouse stores them, and Grafana shows them behind the patient page's round button
4. Settings and export go from the web frontend through the BFF to EXPORT

Good to know:

- Late data is computed again for every window it belongs to; a second delivery changes nothing
- Too little wearing time gives a warning with the reason instead of a result

## In the namespace `plugin-chrono-wear`

| Workload | Purpose |
|---|---|
| **ZEIT**, Deployment `chrono-wear-zeit` | Analyses (Kafka Streams), with a metrics port for Prometheus |
| **EXPORT**, Deployment `chrono-wear-export` | CSV and FHIR export, and the settings. Its Service is `chrono-wear-api`, the name the platform expects |
| ConfigMaps | Default settings and dashboards |

## The services of WATCH

ZEIT and EXPORT keep their names from the thesis. The platform already does the work of the others:

| Service in WATCH | Task | Here |
|---|---|---|
| Ingest (Redpanda Connect) | Takes in the measurements | Import service |
| ZEITprep | Splits batches into single measurements | Telemetry adapter, topic `wearables-telemetry-v1` |
| **ZEIT** | Analyses | **ZEIT** in the plugin |
| FHIRMAP | Maps measurements to FHIR | FHIR mapper |
| Telegraf, InfluxDB | Store measurements and results | ClickHouse |
| **EXPORT** | CSV and FHIR export | **EXPORT** in the plugin |
| Frontend | Charts, settings and export | Web frontend and Grafana |

## Isolation

- Own namespace, Argo CD project and Kafka user
- Network rules: the plugin reaches only its own pods, DNS, Kafka (port 9095) and ClickHouse (port 8443). Only its own pods, the BFF and Prometheus may reach it
- Own read-only ClickHouse login that sees only this plugin's results

## Settings and export

- Page **Settings and export**: one card per analysis, as in WATCH. **Edit** opens its settings, which change while the plugin runs. The card shows what differs from the default and who changed it. Every change is recorded with the user
- Export: results as CSV, or as FHIR bulk export, of all or of one patient or analysis
- By default only admins may change settings or export all patients

## Dashboards

The round button **Circadian** on the patient page opens:

- **Cosinor analysis:** mesor, amplitude, acrophase and goodness of fit (R²)
- **Rhythm stability:** interdaily stability (IS) and intradaily variability (IV)
- **Circadian rhythm index (CRI):** share of the wavelet power in the circadian band, and the power spectrum
- **Scalogram:** wavelet power for every hour and period, as in the thesis, with the cone of influence. Captured once a day
- **Data quality:** arriving and missing data, hours with data, late measurements, and why a result is missing
- **Terms explained:** what the terms mean, with small drawings and the formulas

The first three also show on a time axis which settings were changed.

The switch **Update every 30 seconds** looks for new results while the window is open. The switch **Fixed grid for comparing** gives all charts the same axes, to lay two patients or two time spans side by side.

## Load and delay

Administrators see the current load and delay of all plugins in the web interface (gauge button in the top bar).

From the thesis (chapter 7.2.2), for the original WATCH with its own ingest and InfluxDB:

| Measured there | Result |
|---|---|
| Ingest, 500 measurements per request | Over 30,000 measurements per second, more than 300 times what the thesis asks for |
| From request to result, up to 200 measurements per request | Median 194 to 252 ms, 99 % within 333 to 380 ms |
| The same with 500 per request | Median 408 ms, 99 % within 766 ms (goal: 500 ms) |
| FHIR export of measurements | 137 resources per second, up to about 260 with several at once |
| CSV export | About 180,000 rows per second, about 1 million with 16 to 32 exports at once |

The plugin was not measured in the same way. It waits on purpose until a patient's data stopped arriving, so that late data is computed once, not many times.

## Limits

- Research use only, not a diagnosis
- Needs enough wearing time in each window
- Late data is taken up to 21 days behind the newest measurement (default)
- Kafka access rules are not enforced yet
