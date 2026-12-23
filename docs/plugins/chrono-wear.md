---
hide:
  - toc
---

# chrono-wear

Circadian rhythm analysis of wearable data. Based on WATCH (Wearable-Based Analytical Tracking of Circadian Health), the Bachelor's thesis of **Linus Gustafsson**.
Code: [WearableAnalytics/chrono-wear](https://github.com/WearableAnalytics/chrono-wear) (private repository).

## What it answers

| Analysis | Question |
|---|---|
| Cosinor | How high is the daily curve, and when is its peak? |
| Wavelet | How much of the variation follows a rhythm of about one day? |
| IS/IV | How alike are the days, and how restless is each day? |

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

1. The engine reads measurements from `wearables-telemetry-v1`
2. It writes results, warnings and status to `wearables-derived-v1`
3. ClickHouse stores them, and Grafana shows them behind the patient page's round button
4. Settings and export go from the web frontend through the BFF to `chrono-wear-api`

- Late data is computed again for every window it belongs to; a second delivery changes nothing
- Too little wearing time gives a warning with the reason instead of a result

## In the namespace `plugin-chrono-wear`

| Workload | Purpose |
|---|---|
| `chrono-wear-engine` | Analyses (Kafka Streams), with a metrics port for Prometheus |
| `chrono-wear-api` | Settings and export |
| ConfigMaps | Default settings and dashboards |

## Isolation

- Own namespace, Argo CD project and Kafka user
- Network rules: the plugin reaches only its own pods, DNS, Kafka (port 9095) and ClickHouse (port 8443). Only its own pods, the BFF and Prometheus may reach it
- Own read-only ClickHouse login that sees only this plugin's results

## Settings and export

- Page **Settings and export**: change settings while the plugin runs. Every change is recorded with the user
- Export: results as CSV, or as FHIR bulk export
- By default only admins may change settings or export all patients

## Dashboards

The round button **Circadian** on the patient page opens:

- **Daily rhythm:** peak and height of the daily curve
- **Regularity:** how alike the days are
- **24-hour cycle:** share of the daily rhythm
- **Rhythm map (scalogram):** power of the wavelet for every hour, as in the thesis, with the cone of influence. Captured once a day
- **Data quality:** arriving and missing data, hours with data, late measurements, and why a result is missing

The switch **Fixed grid for comparing** gives all charts the same axes, to lay two patients or two time spans side by side.

## Limits

- Research use only, not a diagnosis
- Needs enough wearing time in each window
- Late data is taken up to 21 days behind the newest measurement (default)
- Kafka access rules are not enforced yet
