# Verify a deployed upload and export

The deployment check sends one synthetic heart-rate reading through the same ingress as a participant, waits for storage confirmation, and retrieves it through the researcher's CSV export. Each run uses a new source-record ID. The result appears in the terminal or in the Argo CD sync operation and Job logs.

## Run the presentation locally

Use Python 3.11 or later and this checkout's dedicated Docker Compose project. The command uses the mock hospital case `C-000000`, the local one-use login helper, and a temporary personal export token. It revokes that token after the run. The synthetic reading remains in the demo database. The helper uses only loopback endpoints.

```sh
cd deploy/local
python3 init_env.py
docker compose -p wearables-smoke-demo up -d --build --wait --wait-timeout 160 traefik wearables-bff extraction-service importservice fhir-mapper-validator telegraf
python3 run_deployment_demo.py
```

| What the audience sees | What was verified |
| --- | --- |
| Export requires authentication | An anonymous CSV request received 401 or 403. |
| Upload archived | The importer returned HTTP 202, the matching SHA-256 of the submitted bytes, one identified record and a receipt ID. |
| Storage observed | The same receipt reports one normalized reading and one confirmed storage write. Pending milestones are printed when observed. |
| Protected CSV returned 72 bpm | The BFF accepted the export credential, extraction could authenticate to db-lord, and the CSV contained exactly one matching source record with the expected patient, timestamp, value and input hash. |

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

## Reading a failure

- **Upload** — verify the case token, ingress and archive readiness. A 202 with inconsistent receipt data also fails.
- **Receipt or storage** — inspect the reported state. For example, `awaiting-delivery` points to delivery to Kafka. `awaiting-storage` means normalization has occurred and the output has not yet been observed in storage. A blocked or rejected receipt ends the check immediately.
- **Export readiness** — check the export account if the BFF returns 401/403. For 502/503 inspect extraction's `/ready`, its db-lord URL, credential and service availability. The HTTP status alone cannot identify which secret is wrong.
- **Authorized CSV export** — inspect the export path and the returned measurement. A truncated stream, missing record, duplicate match or changed value fails the run. The BFF handles upstream stream errors and continues serving other requests.

This check covers receipt-backed ingestion and the protected CSV read path. Device pairing, individual cloud providers, ML jobs and chart rendering have their own acceptance tests.

[Argo CD Helm hook mapping](https://argo-cd.readthedocs.io/en/stable/user-guide/helm/#helm-hooks) · [Project secret management](../gitops/secrets/README.md)

## Local verification, 6 December 2026

A local Argo CD 3.6.4 controller ran the rendered PostSync Job in Kubernetes against a separate Docker Compose deployment of the actual Wearables services, through a local HTTPS ingress. Only the case, credentials and reading were synthetic.

| Scenario | Extraction health / readiness | Argo sync operation |
| --- | --- | --- |
| Correct internal credential | 200 / 200 | Succeeded. The protected CSV contained the submitted 72 bpm reading. |
| Extraction credential rejected by db-lord | 200 / 503 | Failed at export readiness. The upload had already reached storage. |
| Credential restored | 200 / 200 | Succeeded on a fresh reading. |

An interrupted export also exposed an unhandled stream error in the BFF. The proxy now propagates the interrupted response to the client and stays available for subsequent requests. A regression test interrupts a CSV after the headers have reached the client.
