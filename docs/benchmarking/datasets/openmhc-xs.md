# OpenMHC-XS

[OpenMHC-XS](https://doi.org/10.7910/DVN/RIKSK4) is the extra-small release of
[Open My Heart Counts (OpenMHC)](https://myheartcounts.stanford.edu/openmhc) by Stanford University:
de-identified Apple Health and Apple Watch recordings from 593 participants of the My Heart Counts
study, at hourly and minute resolution. We replay it into the development stack to test the
platform on realistic, long recordings.

!!! danger "Licence: research use only, no publication, no redistribution"
    OpenMHC is released under the *Stanford University School of Medicine Controlled Release of
    OpenMyHeartCounts (OpenMHC) and Subsets Research Use Agreement*, which everyone accepts when
    registering for the download. In short:

    - **Personal, non-commercial research use only.** No commercial use, no clinical use, and no
      decisions about patient care based on it.
    - **Every person registers individually.** A copy is for a single person. Colleagues who want
      to use the data, *including looking at replayed cases in the portal or Grafana*, must
      register for OpenMHC themselves and accept the agreement.
    - **No distribution, publication or reproduction** of any part of the data without written
      permission from the Stanford School of Medicine. This covers screenshots, exports, slides,
      papers and copies in repositories or shared drives.
    - **Do not share the download link.**
    - **No re-identification attempts.** Anything that might identify a person or institution is
      reported to the Stanford University Privacy Office.

    The agreement on the [Dataverse page](https://doi.org/10.7910/DVN/RIKSK4) is binding; this
    summary does not replace it.

**Acknowledgement.** OpenMHC-XS is provided by Stanford University and its collaborators
(Schütz et al., *OpenMHC-XS*, Harvard Dataverse, [doi:10.7910/DVN/RIKSK4](https://doi.org/10.7910/DVN/RIKSK4)).
We thank the My Heart Counts participants and the OpenMHC team for making these data available.

## What the replay does

`scripts/openmhc_replay.py` turns OpenMHC participants into Wearables cases:

1. It ranks participants by how much data they have in the replayed window (default: their last
   365 days). The ranking is deterministic, so `--sample` and `--offset` always mean the same
   participants.
2. For each participant it creates one patient named `OpenMHC-XS v1 <hash>` with one active case in
   db-lord. These patients are **not** linked to the portal's demo hospital case IDs: those are
   shared, matched by name, and would mix the replay with colleagues' test data.
3. It computes hourly values from the minute data and sends them as `wearables-numeric/1` batches to
   the public import endpoint (`https://wearables.charite.de/import/ingest`), exactly like the
   mobile app. From there they take the normal path: Kafka, mapper, Telegraf, InfluxDB.

Mapping per hour:

| OpenMHC channel | Wearables type |
|---|---|
| Watch / iPhone steps (watch preferred) | `STEPS` (cumulative) |
| Watch / iPhone walking + running distance | `DISTANCE_WALKING_RUNNING` (cumulative) |
| iPhone flights climbed | `FLIGHTS_CLIMBED` (cumulative) |
| Watch active energy | `ACTIVE_ENERGY_BURNED` in cal (cumulative) |
| Watch heart rate | `HEART_RATE` in bpm, mean of the measured minutes |
| Sleep asleep / in bed | `SLEEP_ASLEEP` / `SLEEP_IN_BED` (minute-exact intervals) |
| Ten workout channels | `EXERCISE_TIME` (minute-exact intervals, HealthKit activity types kept) |

The data keeps its original dates, which lie in the past. In the portal the quick ranges
(*Last 24h*, *Last 7d*) therefore show nothing: set **FROM** and **UNTIL** to the participant's
year. `--shift-end-to YYYY-MM-DD` moves each timeline to end on a chosen date instead.

!!! note "Format details that differ from the public OpenMHC documentation"
    Checked against release v1.2: minute-level heart rate is stored in beats per **second** (with
    0 for unmeasured minutes), and hourly active energy is a per-minute mean. The script handles
    both; the details are in its docstring.

## Running it

### Prerequisites

- You are registered for OpenMHC on Dataverse and accepted the agreement **yourself**.
- `kubectl` access to the development cluster (context `kpkbhm7ch2`, via the deNBI SOCKS tunnel)
  with permission to read Secrets in the `importservice` and `db-lord` namespaces.
- [`uv`](https://docs.astral.sh/uv/), and about 3 GB of free disk space.

### 1. Download and unpack (outside the repository)

Download `dataverse_files.zip` from the [Dataverse page](https://doi.org/10.7910/DVN/RIKSK4) and
compare the archives' MD5 checksums with the ones Dataverse lists. Then unpack only the hourly data;
the minute data (`daily_hf`, 15 GB unpacked) stays packed and is streamed by the script:

```bash
mkdir -p ~/_openmhc/xs ~/_openmhc/hourly
unzip ~/Downloads/dataverse_files.zip 'archives/hourly_trajectory_xs.tar.gz' 'archives/daily_hf_xs.tar.gz' -d ~/_openmhc/xs
tar -xzf ~/_openmhc/xs/archives/hourly_trajectory_xs.tar.gz -C ~/_openmhc/hourly
```

### 2. Dry run (optional)

Writes the upload batches to a folder, without sending anything:

```bash
uv run scripts/openmhc_replay.py plan --data ~/_openmhc/hourly \
  --minute-data ~/_openmhc/xs/archives/daily_hf_xs.tar.gz \
  --sample 2 --max-days 365 --out ~/_openmhc/plan
```

### 3. Upload

Open a port-forward to db-lord (the script creates patients and cases there) and keep it running:

```bash
kubectl -n db-lord port-forward svc/db-lord 18080:8080
```

In a second terminal, load the two secrets without printing them and start the replay. This
example uploads the **next 50** participants (ranks 51 to 100):

```bash
export IMPORT_JWT_SECRET="$(kubectl -n importservice get secret importservice-secrets -o jsonpath='{.data.JWT_SECRET}' | base64 -d)"
export DB_LORD_OPERATOR_TOKEN="$(kubectl -n db-lord get secret db-lord-secrets -o jsonpath='{.data.LEGACY_OPERATOR_TOKEN}' | base64 -d)"
uv run scripts/openmhc_replay.py ingest --data ~/_openmhc/hourly \
  --minute-data ~/_openmhc/xs/archives/daily_hf_xs.tar.gz \
  --sample 50 --offset 50 --max-days 365 \
  --db-lord-url http://localhost:18080 --ingest-url https://wearables.charite.de/import
```

- Reading the minute data takes a few minutes before the first upload; after that each participant
  takes well under a minute.
- The script prints one line per participant with its case ID and keeps the mapping in
  `~/_openmhc/replay-state.json`. Keep that file outside the repository.
- A rerun skips participants already listed in your state file. Others' uploads are not in your
  state file, so agree on ranges (`--offset`) with the team before you start.
- Keep `--max-days 365`, run label `v1` and the same dataset release, otherwise the ranking changes
  and ranges overlap. A new `--run-label` creates new patients and never touches existing ones.
- The import service on the development cluster runs without its upload archive and forwards
  uploads directly to Kafka, so it cannot report processing results. Check a case in the portal
  (with FROM/UNTIL set) instead.

### Options

| Option | Default | Meaning |
|---|---|---|
| `--sample N` | 2 | Number of participants |
| `--offset N` | 0 | Skip the first N of the ranking |
| `--participant ID` | | Replay specific OpenMHC user IDs instead of the ranking (repeatable) |
| `--max-days N` | all | Only each participant's last N days |
| `--shift-end-to DATE` | | Move each timeline to end on this date |
| `--utc-offset-minutes N` | 0 | Time zone declared for OpenMHC's zone-less times |
| `--run-label L` | `v1` | Label in patient names and record keys; a new label means new patients |
| `--case-token-file F` | | Upload into existing portal cases (one case token per line) instead of creating patients |
