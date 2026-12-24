# Original theses and plugins compared

What the two Bachelor's theses (advisor: Elias Grünewald) can do, and where it is now. As of 23 December 2026, from the code, dashboards and texts of WATCH (`a051514`) and CircadianStreams (`b035114`).

✅ there · 🔄 the platform or something else does it · ❌ missing

## WATCH and chrono-wear

| Feature of WATCH | State | Now |
|---|---|---|
| Cosinor: mesor, amplitude, acrophase, goodness of fit (R²) | ✅ | Amplitude, acrophase and R² as charts, the mesor in a sentence. Acrophase in local time instead of UTC |
| Wavelet: circadian rhythm index over time | ✅ | |
| Scalogram | ✅ | The original values for every period and hour. Captured by itself once a day; in WATCH only after "Capture spectrum". New: cone of influence, label at 24 h |
| Scalogram on real step data | ✅ | Works with windows that do not end at midnight UTC |
| Interdaily stability (IS) and intradaily variability (IV) | ✅ | |
| Growing windows, six ways to fill gaps, no result for thin data | ✅ | Late data is computed again; WATCH only counted it |
| Distance as a third measurement | ✅ | |
| Change settings while it runs, one card per analysis | ✅ | Cards and edit window as in WATCH. New: explanations, what differs from the default, and who changed it and when |
| Setting changes below the charts, on the same time axis | ✅ | Marks in the charts and a table "Changed settings"; also a list on the settings page |
| CSV export of the results | ✅ | Filter by date, analysis and patient |
| FHIR export of the results, with validation | ✅ | Same validator. Invalid resources go to a separate file |
| Data quality over time: coverage, late values, rejected windows | ✅ | Tab "Data quality" |
| Missing data and idle patients | ✅ | Checked every hour, missing after 60 minutes, both can be changed |
| Technical monitoring: throughput, backlog, errors | ✅ | "Services in detail", for administrators. Needs Prometheus |
| Load and latency | ✅ | "Load and delay" for administrators, live. The benchmark programs of the thesis stay in the Git history |
| Service names | ✅ | ZEIT and EXPORT keep their names ([the others](chrono-wear.md#the-services-of-watch)) |
| Raw heart rate chart | 🔄 | Standard dashboard of the platform |
| Export of the raw data | 🔄 | The platform's own export service |
| Ingest, splitting, FHIR mapping, InfluxDB, Telegraf | 🔄 | Import service, FHIR mapper, ClickHouse |
| Startup configuration by clicking | 🔄 | File `analyses.yaml` in the chart |

## CircadianStreams and chrono-icu

| Feature of CircadianStreams | State | Now |
|---|---|---|
| Five vital signs, check of the value range, 1-minute median | ✅ | |
| Cosinor, wavelet index (CRI), IS/IV | ✅ | Same methods and windows |
| Course of the vital signs | ✅ | 1-minute medians, with day and night and the normal range |
| Amplitude, R², CRI, IS and IV over time | ✅ | |
| Newest numbers as tiles | ✅ | One row per signal, below a sentence that explains them |
| Status "Rhythm preserved / weakened / disrupted" with a reason | ✅ | Thresholds of the thesis, not confirmed by a clinician |
| Scalogram, with 24-hour band and cone of influence | ✅ | One map of the whole recording from 1-minute medians |
| Known disruptions marked in the charts | ✅ | Red bands and a table. They come from the generator, so only for invented data |
| Rejected values | ✅ | Tab "Data quality": counted per hour, and each value with its reason (at most 20 per patient, signal and hour) |
| Generator with disruptions and scenarios | ✅ | |
| Replay of hospital data from CSV | ✅ | Off by default. Only for data that may be used |
| Recovery after a crash | ✅ | |
| Refresh by itself | ✅ | Switch "Update every 30 seconds"; every 45 seconds in the original. Without the freshness dot |
| Light therapy: suggested light over 24 hours | ✅ | Tab of its own, not a treatment recommendation |
| Light ceiling demo with a strip of light | ✅ | Below both light ceiling tabs, for the open patient |
| Drawing of the room with bed and ceiling (thesis proposal, Figure 2) | ✅ | Tab "Light ceiling, bed view" |
| Load and latency | ✅ | Load test with an invented stream in the format of the hospital's export ([results](chrono-icu.md#load-and-delay)) |
| Choice of patient and signal | 🔄 | The patient comes from the patient page; all signals are shown together |

## New, in neither thesis

- **Fixed grid for comparing:** the same axes in all charts, lines in 10 % steps
- **3D light ceiling (beta):** a room with a luminous ceiling, optional simple figure by recorded sex and age
- **Update every 30 seconds** in both plugins

## Left out on purpose

The theses' own FHIR mapping, InfluxDB and the export of raw data: the platform has these already.
