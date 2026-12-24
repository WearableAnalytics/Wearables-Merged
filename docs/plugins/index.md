# Plugins

A plugin adds an analysis to the platform without changing its services. It is a Helm chart in its own repository that reads measurements from Kafka and writes results back to Kafka. The platform installs it from one entry in the plugin list ([how to add one](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/gitops/ADDING-A-PLUGIN.md)).

| Plugin | Question for clinicians | Data | Based on |
|---|---|---|---|
| [demo](write-your-own.md) | How many steps did a patient walk each day? | Steps from wearables | Example to copy |
| [chrono-wear](chrono-wear.md) | How strong and stable is a patient's circadian rhythm, and when is its acrophase? | Heart rate and steps from wearables | WATCH, Bachelor's thesis of Linus Gustafsson (advisor: Elias Grünewald) |
| [chrono-icu](chrono-icu.md) | Is the circadian rhythm of the vital signs preserved, weakened or disrupted? | ICU vital signs, **synthetic only** | CircadianStreams, Bachelor's thesis of Daniil Cherepko (advisor: Elias Grünewald) |

Results are for research, not a diagnosis. What the theses could do and where it is now: [comparison](feature-comparison.md).

## What every plugin gets

- Its own namespace `plugin-<name>` with network rules, quota and default limits
- Its own Argo CD project, limited to its repository and namespace
- Its own Kafka user
- A round button on the patient page with its dashboards, with an optional update every 30 seconds
- Its line in **Plugin load and delay**, a page for administrators (gauge button in the top bar)

Kafka access rules are prepared but **not enforced yet**: until Kafka authorization is switched on, a logged-in plugin can read and write every topic.
