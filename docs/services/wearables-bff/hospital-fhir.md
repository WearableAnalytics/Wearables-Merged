# Hospital FHIR Server

"Add Case" looks up the case number in a FHIR server. By default this is a dummy server ([Blaze](https://github.com/samply/blaze)) with synthetic patients. Any other FHIR R4 server can be configured instead.

## Dummy Server

- Chart: `gitops/apps/services/fhir-dummy`. Locally it is part of `deploy/local/docker-compose.yml`
- It has no login. In the cluster, a NetworkPolicy admits only the BFF and the seed job
- The seed job loads `files/seed.json` after every sync: 50 [demo patients](demo-patients.md) and a few [special cases](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/deploy/local/README.md#test-patients)
- To change the demo patients, edit the names in `scripts/generate_fhir_demo_patients.py` and run it

!!! warning "Synthetic data only"
    Never load real patient data into the dummy server or a local stack.

## Use Another FHIR Server

1. In `gitops/setup/argocd/apps/values.yaml`, switch the dummy off and enter the server:

    ```yaml
    hospitalFhir:
      dummy: false
      baseUrl: "https://fhir.example.org/fhir"
      caseIdSystem: "https://example.org/fhir/sid/case-number"
      patientIdSystem: "https://example.org/fhir/sid/patient-number"
    ```

2. If the server needs a login (HTTP Basic auth), seal both values. The script asks for each one:

    ```bash
    ./gitops/secrets/seal.sh set wearables-bff/wearables-bff-secrets FHIR_USERNAME
    ./gitops/secrets/seal.sh set wearables-bff/wearables-bff-secrets FHIR_PASSWORD
    ```

3. Merge both changes together. The BFF does not start with a login and the dummy's HTTP address
4. After the sync, restart the BFF: `kubectl -n wearables-bff rollout restart deployment/wearables-bff`
5. Argo CD no longer manages the dummy server, but leaves it running. Remove it and its data with `kubectl delete namespace fhir-dummy`

| Setting | Rules |
|---|---|
| `baseUrl` | HTTPS address up to the FHIR base, without login, query or fragment |
| `caseIdSystem`, `patientIdSystem` | `system` of the case number in `Encounter.identifier` and of the patient number in `Patient.identifier` |
| `FHIR_USERNAME`, `FHIR_PASSWORD` | Optional, both or neither. Only in the Secret, never in the URL or a values file |

Without Argo CD, set the BFF variables directly, see the [BFF README](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/services/backend/wearables-bff/README.md#hospital-cases).

## What the Server Must Provide

- `GET Encounter?identifier=<system>|<case number>&_include=Encounter:patient`
- `GET Patient/<id>`, used if the search result lacks the patient
- For each case: a patient with a patient number and a name. Birth date and sex are optional

!!! warning "Existing patients"
    Patients are recognized by `patientIdSystem` and patient number. If either changes, the platform creates new patients and does not connect them to the existing ones.
