---
hide:
  - toc
---

# chrono-icu

Circadian rhythm analysis of ICU vital signs. Based on CircadianStreams, the Bachelor's thesis of **Daniil Cherepko** (advisor: Elias Grünewald).
Code: [WearableAnalytics/chrono-icu](https://github.com/WearableAnalytics/chrono-icu) (private repository).

!!! warning "Synthetic data only"
    The plugin runs with invented patients. It is not connected to hospital data.

## What it answers

| Result | Question |
|---|---|
| Cosinor, last 24 hours | What are mesor, amplitude and acrophase? |
| Wavelet, last 5 days | How clearly do the vital signs follow a 24-hour rhythm? |
| IS/IV, last 5 days | How stable is the rhythm between days, and how fragmented within a day? |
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
2. The Flink pipeline leaves out impossible values and reports them, builds one-minute values and computes the analyses every hour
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

## Replay of a recording

Instead of the invented patients, the plugin can replay a recorded export (CSV) of ICU vital signs. It is off by default, and needs the approval for the data.

1. Export one row per reading: patient number, time with offset, signal, value and unit
2. Name the platform's patient ID for each patient number in a second file. The patient numbers are not sent
3. Look at the file with `--dry-run`: it shows signals, units, time span and what would be left out
4. Put both files on a volume of the plugin and turn on the replay Job

The exact format and all steps are in the plugin's [README](https://github.com/WearableAnalytics/chrono-icu/blob/main/deploy/README.md#replay-of-hospital-data) (private repository).

## Settings and export

None. The analyses are set in the chart. The settings page shows the plugin's name and version.

## Dashboards

| Tab | Shows |
|---|---|
| Cosinor analysis | The newest numbers per signal, mesor, amplitude and acrophase |
| Rhythm strength and stability | Status with its reason, circadian rhythm index (CRI), R², IS and IV |
| Scalogram | Wavelet power of every period over time, with the cone of influence |
| Data quality | Values that arrived, were left out or came too late |
| Light plan | Brightness and colour temperature over 24 hours |
| 3D light ceiling (beta) | A room with a luminous ceiling in the light of this plan, at any time of day |
| Light ceiling, bed view | The drawing from Daniil Cherepko's thesis proposal, in the same light |
| Terms explained | What the terms mean, with small drawings and the formulas |

The light plan and the first three have a fixed grid for comparing. All tabs can update every 30 seconds.

**Red bands** mark the known disruptions that the generator put into the invented data. They are not a finding.

**Light ceiling.** Brightness and colour come from the unchanged light schedule of the thesis. It needs the acrophase
and the circadian rhythm index. The room in 3D is new; the colour fields that drift over the ceiling are decoration.
The bed is empty. A switch shows a simple figure without a face, by the recorded sex and age. It is a research
demonstration, not a treatment recommendation.

## Load and delay

Can the plugin take the stream of a real ICU? Tested with an **invented** stream in the format of the hospital's export, on a Mac with the limits of the chart (2 CPUs, 1.5 GiB):

| Stream | Values per second | Result |
|---|---|---|
| 30 beds, 5 signals, 1 value per second | 150 | Results about 4 s after the end of each minute |
| The same beds, 2 hours at once | as fast as possible | About 106,000 values per second |
| 4 beds, 5 signals, 500 values per second | 10,000 | Kept up, results after 5 to 6 s (1 minute, 20 results) |
| 30 beds, 7 days at once, with all long analyses | as fast as possible | Not finished: the computer's disk was full after about 7 minutes |

So speed is no problem for one ICU. **Storage is:** with one value per second, 30 beds need about 300 MB a day in each copy of the Kafka topic, 110 GB in the year that it is kept (calculated). The volumes of the platform's Kafka have 5 GiB and would be full after about two weeks. A real stream needs larger volumes or a much shorter storage time. ClickHouse and a cluster were not part of this test.

From the thesis (chapter 8.4, desktop computer with an i5-12600K, one Flink slot):

| Measured there | Result |
|---|---|
| 8 patients, 7 days | 17,400 values per second |
| 32 patients | about 38,000 values per second |
| 124 patients, 37.5 million values | Finished without running out of memory |
| 4 patients, 5 signals, 500 values per second | about 380,000 values per second |
| Time from measurement to result | Median 13 s, 95 % within 27 s, at most 31 s |

The numbers are not directly comparable: other computer, other database, other measuring points.

## Limits

- Research use only, not for treatment decisions
- Too little data in a window gives a warning instead of a result
- The last hour of the data has no result
- With the default settings the invented patients are **not visible** on the platform; they need their own cases ([how](https://github.com/WearableAnalytics/chrono-icu/blob/main/deploy/README.md#the-invented-patients))
- Kafka access rules are not enforced yet
