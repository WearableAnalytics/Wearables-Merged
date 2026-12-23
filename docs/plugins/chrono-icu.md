---
hide:
  - toc
---

# chrono-icu

Circadian rhythm analysis of ICU vital signs. Based on CircadianStreams, the Bachelor's thesis of **Daniil Cherepko**.
Code: [WearableAnalytics/chrono-icu](https://github.com/WearableAnalytics/chrono-icu) (private repository).

!!! warning "Synthetic data only"
    The plugin runs with invented patients. It is not connected to hospital data.

## What it answers

| Result | Question |
|---|---|
| Cosinor, last 24 hours | When is the peak of the day, and how strong is the change between day and night? |
| Wavelet, last 5 days | How clearly do the vital signs follow a 24-hour rhythm? |
| IS/IV, last 5 days | How alike are the days, and how restless is the signal? |
| Rhythm status | A summary of the state of the rhythm |

Signals: heart rate, systolic and diastolic arterial pressure, oxygen saturation, respiratory rate.

## Architecture

<div class="arch-widget" data-wearables-arch data-arch-set="chrono-icu">
  <div class="arch-toolbar">
    <span class="arch-toolbar-label">Grey exists already, colour is new. Click a box for details.</span>
    <button type="button" class="arch-expand-btn" data-arch-fullscreen aria-label="Toggle fullscreen diagram">⤢ Fullscreen</button>
  </div>

  <div class="arch-canvas-wrap" data-arch-svg="../../assets/arch-plugin-chrono-icu.svg"></div>

  <div class="arch-inspector" aria-live="polite"></div>
</div>

## How data flows

1. The generator Job writes invented vital signs to `chrono-icu-vitals-v1` (an optional CSV replay Job is off by default)
2. The Flink pipeline drops impossible values, builds one-minute values and computes the analyses every hour
3. It writes results, warnings and status to `wearables-derived-v1`
4. ClickHouse stores them, and Grafana shows them behind the patient page's round button

5. For the light ceiling, the page server reads the newest results of the open patient from ClickHouse

It does not read the platform's measurements.

## In the namespace `plugin-chrono-icu`

| Workload | Purpose |
|---|---|
| Deployment `chrono-icu` | The Flink pipeline, one pod |
| Volume `chrono-icu-state` | Checkpoints |
| Generator Job | Fills the topic once: 9 days, 6 patients |
| CSV replay Job | Optional, off by default |
| Deployment `chrono-icu-api` | Serves the pages with the light ceiling and the light plan of one patient |
| ConfigMap | Dashboards |

## Isolation

- Own namespace, Argo CD project and Kafka user
- Network rules: the plugin reaches only its own pods, DNS, Kafka (port 9095) and ClickHouse (port 8443). Only its own pods, the BFF and Prometheus may reach it
- Its ClickHouse login reads only its own results
- The pages run in a sandbox: they have no session, cannot call the platform, and see only the light plan, age and sex of the open patient

## Settings and export

None. The analyses are set in the chart. The settings page shows the plugin's name and version.

## Dashboards

| Tab | Shows |
|---|---|
| Daily rhythm of the vital signs | Peak of the day and swing |
| Strength of the day-night rhythm | Status with its reason, R², regularity |
| Rhythm map (scalogram) | Strength of every rhythm over time, with the cone of influence |
| Light plan | Brightness and colour temperature over 24 hours |
| 3D light ceiling (beta) | A room with a luminous ceiling in the light of this plan, at any time of day |
| Light ceiling, bed view | The drawing from Daniil Cherepko's thesis proposal, in the same light |

The first four have a fixed grid for comparing.

**Light ceiling.** Brightness and colour come from the unchanged light schedule of the thesis. It needs the peak of the
day and the strength of the rhythm. The room in 3D is new; the colour fields that drift over the ceiling are decoration.
The bed is empty. A switch shows a simple figure without a face, by the recorded sex and age. It is a research
demonstration, not a treatment recommendation.

## Limits

- Research use only, not for treatment decisions
- Too little data in a window gives a warning instead of a result
- The last hour of the data has no result
- With the default settings the invented patients are **not visible** on the platform; they need their own cases ([how](https://github.com/WearableAnalytics/chrono-icu/blob/main/deploy/README.md#the-invented-patients))
- Kafka access rules are not enforced yet
