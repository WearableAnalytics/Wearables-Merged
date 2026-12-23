# Plugins

A plugin adds an analysis to the platform without changing its services. It is a Helm chart in its own repository that reads measurements from Kafka and writes results back to Kafka. The platform installs it from one entry in the plugin list ([how to add one](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/gitops/ADDING-A-PLUGIN.md)).

| Plugin | Question for clinicians | Data | Based on |
|---|---|---|---|
| [chrono-wear](chrono-wear.md) | How strong, regular and well timed is a patient's daily rhythm? | Heart rate and steps from wearables | WATCH, Bachelor's thesis of Linus Gustafsson |
| [chrono-icu](chrono-icu.md) | Does the day-night rhythm of the vital signs fade? | ICU vital signs, **synthetic only** | CircadianStreams, Bachelor's thesis of Daniil Cherepko |

Results are for research, not a diagnosis.

## What every plugin gets

- Its own namespace `plugin-<name>` with network rules, quota and default limits
- Its own Argo CD project, limited to its repository and namespace
- Its own Kafka user
- A round button on the patient page with its dashboards

Kafka access rules are prepared but **not enforced yet**: until Kafka authorization is switched on, a logged-in plugin can read and write every topic.
