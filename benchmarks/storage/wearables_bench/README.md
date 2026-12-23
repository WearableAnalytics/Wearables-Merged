# Platform benchmarks

Load tests of the whole platform on one computer, with data from the [persona generator](../persona_gen/README.md).
They measure reads of the web app, the extraction API, db_lord and GraphQL, exports, analysis queries in ClickHouse, and
uploads from the first byte until the readings can be queried.

The platform, its databases and the load generator share one computer. Use the results to compare two versions and to
find weak spots. They do not predict production. The tool only talks to its own local Docker stack.

## Run

Needs Docker with Compose, `uv`, about 8 GB of free memory, and free ports 80, 3001, 5432, 8000 and 8123. On Windows, run
it inside WSL from a clone in the WSL file system: image builds need LF line endings. Run from `benchmarks/storage`:

```sh
uv sync --all-packages
uv run wearables-bench up                 # build and start the stack (Compose project wearables-bench)
uv run wearables-bench list               # scenarios and operations
uv run wearables-bench run smoke          # one to two minutes, checks that everything works
uv run wearables-bench run reads --repeat 3
uv run wearables-bench down               # remove the stack with its data and images
```

**`run` empties the stack's telemetry store, patients and upload archive first**, so that every run starts from the same
state. The stack is separate from the development stack in `deploy/local`: it has its own Compose project, volumes and
credentials (`.local/stack.env`). Both use the same ports, so stop one before you start the other.

Each run writes to `.local/results/<time>-<scenario>/`:

- `report.md`: the tables below
- `result.json`: everything the report is made from, with commit, host, scenario and seed
- `requests-<round>-<step>.parquet`: every request

## Memory

The platform lets all ClickHouse queries of its services use 4 GB together (`users.sql`), and its Kubernetes values give
ClickHouse 4 CPUs and 8 GB. The local containers have no limit of their own. `up --query-memory 24` raises the first limit,
to see what the platform does when memory is not the bottleneck. The report names the limit of each run.

## Compare two versions

`--repo` points the tool at another checkout. Remove the first stack before you start the second one.

```sh
uv run wearables-bench up   --repo ~/platform-main
uv run wearables-bench run reads --repo ~/platform-main --repeat 3 --out .local/results/main
uv run wearables-bench down --repo ~/platform-main
uv run wearables-bench up   --repo ~/platform-branch
uv run wearables-bench run reads --repo ~/platform-branch --repeat 3 --out .local/results/branch
uv run wearables-bench down --repo ~/platform-branch
uv run wearables-bench compare .local/results/main .local/results/branch
```

Generated datasets stay in `.local/data`, so both versions get the same data.

## Scenarios

| Scenario | Question |
| --- | --- |
| `smoke` | Does every operation work? |
| `capacity` | How many requests per second does each read reach, and which container limits it? |
| `reads` | How do web app and service reads behave as load rises? |
| `dense_reads` | The same for watches that store heart rate every five seconds |
| `long_history` | Do three years per patient slow down short and long ranges? |
| `many_patients` | Do a thousand patients slow down reads of one patient, the case list and cohort queries? |
| `research` | How long do exports, source comparison and analysis queries take? |
| `export_files` | CSV against Parquet. Needs a version with the Parquet export |
| `ingest` | How many uploads per second does the platform keep up with, and what is its limit? |
| `ingest_shapes` | How do cohorts with different sync behaviour load the upload path? |
| `mixed` | Do uploads and exports slow down the web app? |

Scenarios are TOML files in `src/wearables_bench/scenarios/`; `run` also takes the path of your own file:

```toml
description = "Dashboards while uploads arrive."

[[data]]                  # stored before the first step
profile = "typical"       # a persona generator profile
personas = 40             # personas, days and seed override the profile
copies = 5                # store every persona five times, as separate patients

[[step]]
name = "reads-with-uploads"
seconds = 20              # measured time, after `warmup` seconds
warmup = 3
load = [                  # these run at the same time
    { operation = "dashboard", rate = [1, 4, 8], window_days = 28 },
    { operation = "upload", rate = 1, data = { profile = "resends", personas = 10, days = 7 } },
]
```

Each load has one arrival model. A list of values runs the step once per value.

- `rate`: requests per second that arrive at random, whether or not earlier ones are answered. Use it for latency.
- `clients`: users that each send the next request when the last one is answered. Use it for the highest throughput.
- `speed`: uploads at the sync times of the dataset, that many times faster. Use it for realistic bursts.

## How it measures

- **Latency** counts from the planned send time. If the platform falls behind, waiting requests get slower in the report
  instead of being sent later unnoticed.
- **Uploads** are the app's request bodies for new patients, signed like the web backend signs them. One phone sends one
  upload at a time. *Queryable* is the time until ClickHouse returns the readings.
- **Stored data** skips the importer, which would take hours. One reading of every type goes through the real pipeline
  first, and ClickHouse builds the bulk rows from those stored rows (`bulk_load.sql`), so a change of the mapping needs no
  change here. Bulk rows have no upload receipts.
- **Fully merged start**: reads get slower with every file (part) that ClickHouse has not merged yet. Each run starts from
  merged partitions, so runs are comparable. A store that receives uploads all day has more parts and reads more slowly.
- **Containers and queries**: `docker stats` during the step, and the most expensive queries from `system.query_log`.
- **Notes** in the report point out failed requests, a platform that is slower than the load, and a load generator that
  sent its requests late. In the last case the numbers say more about this computer than about the platform.

## Limits

- Everything shares one computer, including page cache and CPU. ClickHouse, Kafka and PostgreSQL run as single nodes.
- The importer accepts 50 MB and 1000 uploads per patient and hour. A high `speed` packs days into seconds, so dense data
  can reach that budget and fail with status 429, which real phones would not.
- Grafana, the InfluxDB path and the cloud connector are not covered.
- `sql` uses db_lord's ClickHouse user directly and shows the lower bound of what the services could reach.
