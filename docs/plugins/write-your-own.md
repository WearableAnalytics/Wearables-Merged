# Write your own plugin

Start from the demo plugin: [WearableAnalytics/wearables-plugin-demo](https://github.com/WearableAnalytics/wearables-plugin-demo) (private repository). It adds up the steps per patient and day, in about 200 lines of Python.

| Step | What you do |
|---|---|
| 1. Copy | A new private repository, and your plugin's name instead of `demo` |
| 2. Calculate | Replace one file, `app/calculation.py`: measurements of one day in, results out |
| 3. Show | Change the Grafana dashboard. Write its texts for clinicians |
| 4. Test | Unit tests, chart check, and a test with Kafka and ClickHouse on your computer. Invented data only |
| 5. Release | Push a version tag. CI builds the image |
| 6. Install | A pull request with your entry in the platform's plugin list |

The [tutorial](https://github.com/WearableAnalytics/wearables-plugin-demo/blob/main/docs/tutorial.md) explains every step, the [reference](https://github.com/WearableAnalytics/wearables-plugin-demo/blob/main/docs/reference.md) the message format, limits and common mistakes. The binding rules are in [Adding a plugin](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/gitops/ADDING-A-PLUGIN.md).

A plugin sees the measurements of all patients. A maintainer reviews its code before it is installed.

**When the demo is not enough:** it keeps a few days in memory and runs as one pod. For long windows or much data use a stream processor, as [chrono-wear](chrono-wear.md) (Kafka Streams) and [chrono-icu](chrono-icu.md) (Flink) do.
