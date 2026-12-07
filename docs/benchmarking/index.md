# Benchmarking

Load and performance benchmarks (ingestion, mapping, end-to-end, ML evaluation) live in
[`benchmarks/`](https://github.com/WearableAnalytics/Wearables-Merged/tree/main/benchmarks) and
run as Kubernetes Jobs; see its README.

Synthetic load shows how fast the platform is. Realistic data shows whether the platform is right:
whether dashboards, aggregations and analyses behave on months of real wearable recordings. For
that, the [data sets](datasets/index.md) section describes external data sets we can replay into a
development stack, and how.
