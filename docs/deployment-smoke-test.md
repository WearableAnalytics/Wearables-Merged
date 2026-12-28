# Verify a deployed upload and export

The deployment check sends one synthetic heart-rate reading through the same ingress as a participant, waits for storage confirmation, and retrieves it through the researcher's CSV export. Each run uses a new source-record ID. The terminal and Kubernetes Job logs show the result and elapsed time for each step. An optional PostSync check also reports its outcome to Argo CD.

## Verify the selected telemetry store

The check follows the team's [telemetry backend switch](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/gitops/setup/clickhouse-rollout/README.md). The importer verifies storage and db-lord reads the CSV data from the configured backend. The check uses their public API responses and needs no database credentials.

When switching stores, wait for the importer and db-lord to finish rolling out the same setting. Verify the setting on both deployments, then run the check with a fresh reading. During parallel writes, a successful API check alone cannot tell which store served each request. Run once before the switch and again afterwards. The ClickHouse adapter starts at the end of the stream, so old readings may exist only in InfluxDB.

## Run the presentation locally

Use Python 3.11 or later and this checkout's dedicated Docker Compose project. The command uses the synthetic hospital case `C-000000` from the dummy FHIR server, the local one-use login helper, and a temporary personal export token. It revokes that token after the run. The synthetic reading remains in the demo database. The helper uses only loopback endpoints.

```sh
cd deploy/local
python3 init_env.py
python3 ../../scripts/sync-measurement-mapping.py
docker compose -p wearables-smoke-demo build db-lord wearables-bff extraction-service importservice fhir-mapper-validator
docker compose -p wearables-smoke-demo up -d --no-build --wait --wait-timeout 180 traefik wearables-bff extraction-service importservice fhir-mapper-validator telegraf
python3 run_deployment_demo.py
```

These commands use the default InfluxDB setup and build the shared importer and migration image once. For a local ClickHouse run, follow the [ClickHouse setup](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/deploy/local/clickhouse/README.md) in a separate synthetic project. Start the adapter and wait for its Kafka partition assignments before uploading. Set `TELEMETRY_STORAGE_BACKEND=clickhouse` for both the importer and db-lord and use the same local configuration for the demo helper.

| What the audience sees | What was verified |
| --- | --- |
| Export requires authentication | An anonymous CSV request received 401 or 403. |
| Upload archived | The importer returned HTTP 202, the matching SHA-256 of the submitted bytes, one identified record and a receipt ID. |
| Storage observed | The same receipt reports one normalized reading and one confirmed storage write. Pending milestones are printed when observed. |
| Protected CSV returned 72 bpm | The BFF accepted the export credential, extraction could authenticate to db-lord, and the CSV contained exactly one matching source record with the expected patient, timestamp, value and input hash. |

Each `TIME` line measures elapsed time as seen by the client, including a failed step. The archive-to-storage interval includes receipt polling and any retry delay. The total covers the runner from setup through CSV verification. Pod scheduling and image pulls happen before the runner starts.

Run `docker compose -p wearables-smoke-demo stop` in the same directory after the demo. This preserves the local database and the generated `.env` for the next presentation.

## Enable the Argo CD check

1. Deploy the db-lord version with `HEAD /telemetry/ready` before updating extraction and its probe. The route uses the existing telemetry operator credential. Extraction's `/health` checks the process. Its `/ready` returns 503 when db-lord is unreachable or rejects that credential. The public BFF keeps the normal export authorization rules.
2. Provision a dedicated synthetic patient/case and a dedicated approved research account in the test environment. Create its export token through **API Access**. The personal export token has the account's existing export privileges. Store it as a credential. The check never needs an admin password, JWT signing key, database password or Kubernetes API access.
3. Create a Secret in the **importservice namespace** using the team's Sealed Secrets process. Supply keys `SMOKE_PATIENT_ID` (the synthetic patient's UUID), `SMOKE_CASE_TOKEN` (that case's enrollment JWT), and `SMOKE_EXPORT_TOKEN`. The client checks the configured patient against the case token before sending a reading. The importer independently authenticates the token. Rotate expired or revoked tokens through the normal application workflow.
4. Use an importer image from this change. Enable the check in the importservice Helm values for the target environment. Supply its actual participant-facing HTTPS origin and the name of the Secret. The runner uses normal TLS certificate validation.

```yaml
deploymentCheck:
  enabled: true
  baseUrl: https://wearables.example.org
  existingSecret: wearables-deployment-check
```

5. Run a full sync of the **importservice** application. Open **Last Sync → PostSync → importservice-deployment-check → Logs**. The most recent Job remains available until the next run. The check waits up to 120 seconds for storage. Kubernetes bounds the whole Job to 180 seconds, including startup. A failing Job marks that sync operation as failed. After correcting the dependency, sync again.

The chart uses Helm post-install/post-upgrade hooks, which Argo CD maps to PostSync. The existing migration remains a pre-install/pre-upgrade hook. The shared environment keeps the check disabled until its credentials are provisioned. The applications sync independently. After a release affecting several applications, run the full importer sync once the related services have rolled out. A change to another application alone does not trigger this Job.

## Run again without syncing the importer

Set `deploymentCheck.manualEnabled: true` alongside the same `baseUrl` and `existingSecret`. Apply or sync the chart once to install the template. The manual option and the PostSync option (`enabled`) are independent and both default to false.

In the Argo CD application tree, select the **importservice-manual-check** CronJob and choose **Create Job**. Leave the schedule suspended. Open the new Job's Pod logs to see the individual checks and timings. The action requires permission to run the CronJob action in Argo CD. Each invocation writes one new synthetic reading. Kubernetes cleans up the finished manual Job and its Pod after 24 hours. The manual Job reports its own outcome separately from the last sync.

An operator with Kubernetes Job creation access can also run the same template directly. Substitute the release name and namespace if they differ.

```sh
job="smoke-$(uuidgen | tr '[:upper:]' '[:lower:]')"
kubectl -n importservice create job "$job" --from=cronjob/importservice-manual-check
kubectl -n importservice wait --for=condition=complete "job/$job" --timeout=190s
kubectl -n importservice logs "job/$job"
```

Argo CD 3.6.4 uses the UTC minute in the name generated by **Create Job**. If the first Job still exists and you need two runs within that minute, use the unique-name command above. [Argo CD CronJob action](https://github.com/argoproj/argo-cd/blob/v3.6.4/resource_customizations/batch/CronJob/actions/create-job/action.lua)

## Reading a failure

- **Upload** — verify the case token, ingress and archive readiness. A 202 with inconsistent receipt data also fails.
- **Receipt or storage** — inspect the reported state. For example, `awaiting-delivery` points to delivery to Kafka. `awaiting-storage` means normalization has occurred and the output has not yet been observed in storage. A blocked or rejected receipt ends the check immediately. Only receipt GETs that return HTTP 502, 503 or 504 are retried, at most three times across the run, with delays of 1, 2 and 4 seconds within the original storage deadline. The runner keeps querying the same receipt ID. It sends a single upload. HTTP 401/403, malformed receipts and TLS errors fail immediately.
- **Export readiness** — check the export account if the BFF returns 401/403. For 502/503 inspect extraction's `/ready`, its db-lord URL, credential and service availability. The HTTP status alone cannot identify which secret is wrong.
- **Authorized CSV export** — inspect the export path and the returned measurement. A truncated stream, missing record, duplicate match or changed value fails the run. The BFF handles upstream stream errors and continues serving other requests.

This check covers receipt-backed ingestion and the protected CSV read path. Device pairing, individual cloud providers, ML jobs and chart rendering have their own acceptance tests.

[Argo CD Helm hook mapping](https://argo-cd.readthedocs.io/en/stable/user-guide/helm/#helm-hooks) · [Project secret management](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/gitops/secrets/README.md)

## Local verification, 6 December 2026

A local Argo CD 3.6.4 controller ran the rendered PostSync Job in Kubernetes against a separate Docker Compose deployment of the actual Wearables services, through a local HTTPS ingress. Only the case, credentials and reading were synthetic.

| Scenario | Extraction health / readiness | Argo sync operation |
| --- | --- | --- |
| Correct internal credential | 200 / 200 | Succeeded. The protected CSV contained the submitted 72 bpm reading. |
| Extraction credential rejected by db-lord | 200 / 503 | Failed at export readiness. The upload had already reached storage. |
| Credential restored | 200 / 200 | Succeeded on a fresh reading. |

An interrupted export also exposed an unhandled stream error in the BFF. The proxy now propagates the interrupted response to the client and stays available for subsequent requests. A regression test interrupts a CSV after the headers have reached the client.

With both Helm options enabled, a local Argo CD 3.6.4 controller completed the PostSync check and ran a separate Job through its built-in **Create Job** action. The manual run verified the CSV in 4.609 s. The previous sync start time and hook Job UID stayed unchanged, and the CronJob remained suspended. In a separate local run, the first receipt GET returned an injected HTTP 503. The test proxy observed one upload and three GETs for the same receipt, followed by a successful export. A third run used a revoked export credential. The manual Job reported confirmed storage followed by HTTP 401 at export readiness. The prior successful sync kept its original status. These observations describe individual local runs.
