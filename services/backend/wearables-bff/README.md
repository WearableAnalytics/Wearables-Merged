# Wearables BFF

This branch keeps the existing registration, admin approval, email-link login and practitioner/researcher/admin workflows.
Staff authority is stored in db_lord PostgreSQL, including requests, revisions, login proofs and session revocation versions.
`USE_MOCK_DATA` changes clinical data only; it never enables in-memory staff accounts.

See [the branch guide](../../../docs/accounts-and-permissions.md) for the exact changes, setup, limits and verification.

```sh
npm ci
# Configure the variables from .env.example and migrate db_lord first.
npm run dev
```

The BFF needs distinct `CONTROL_WRITE_TOKEN`, `API_TOKEN_SERVICE_TOKEN`, `DATABASE_OPERATOR_TOKEN` and a private `JWT_SECRET`.
`DATABASE_OPERATOR_TOKEN` matches db_lord's `LEGACY_OPERATOR_TOKEN`. Production uses HTTPS browser/database URLs and secure cookies.
`BREVO_API_KEY` may be absent or `disabled` during rollout. The BFF starts, but new email-login requests return 503 before any account lookup or proof creation.
The response is the same for all valid email addresses. Existing sessions and already-issued links still require normal stored-authority checks.
No login link, proof or recipient is logged as a fallback. A real provider key and configured sender enable normal email delivery after a controlled restart.
The development email shortcut must be explicitly enabled and is limited to loopback URLs. Development sends no email.

Public registration creates a pending record, never admin/approved access. With email available, `/api/login` gives a generic response unless the explicit local shortcut is active.
Email proofs are one-use database records. Protected routes use current stored roles and approval; admin changes include the displayed record revision.

The existing case, enrollment and extraction paths remain. Fine-grained case/study policy is separate work.
Keep extraction, database and Grafana backends private. Grafana should use this BFF's `/api/me` for current session authority.

Verification: `npm run typecheck`, `npm test`, and the real PostgreSQL/BFF integration test listed in the branch guide.

## Hospital cases

"Add Case" looks up the exact case number, either in a FHIR server or in the static list in `src/mockData.ts`. To switch the deployed platform to another server, see [Hospital FHIR Server](../../../docs/services/wearables-bff/hospital-fhir.md).

| Setting | Meaning |
|---|---|
| `HOSPITAL_CASE_SOURCE` | `mock` (default) or `fhir`. Production accepts only `fhir`, and `fhir` needs `USE_MOCK_DATA=false` |
| `FHIR_BASE_URL` | FHIR base address, e.g. `http://localhost:8090/fhir` |
| `FHIR_TIMEOUT_MS` | Time limit for one lookup, default 10000 |
| `FHIR_CASE_ID_SYSTEM`, `FHIR_PATIENT_ID_SYSTEM` | Identifier systems of the case number and the patient number |
| `FHIR_USERNAME`, `FHIR_PASSWORD` | Optional HTTP Basic login. Both or neither, HTTPS only |

- **Query:** `Encounter?identifier=<system>|<number>&_include=Encounter:patient`. If several Encounters match, the hospital-level one (`einrichtungskontakt`) is used. Matches for different patients are an error.
- **Patient:** if the search result lacks the patient, it is read once with `Patient/<id>`, only from a relative reference. A case whose patient, patient number or name is missing is an error, and nothing is created.
- **Patient matching:** by `charite_id`, never by name. It is the patient number if that is a UUID, otherwise the UUIDv5 of `<system>|<patient number>` (`src/services/hospitalCases.ts`). Changing the system, namespace or format detaches existing patients.
- **Active case:** a patient's active case is reused, also when another case number was entered. db_lord creates it under a lock per patient, so parallel requests open only one. The case keeps the number it was created from (`cases.hospital_case_id`); older cases have none.
- **Unknown birth date:** a missing or partial date is left out. Such a patient has no verifier, so `POST /cases/verify-token` answers 409 `BIRTH_DATE_UNKNOWN`.
- **Limit:** 10 different case numbers per user within 60 minutes, for searching and creating together, counted in db_lord. Repeating a number is free, numbers that do not exist count. Then 429 with `Retry-After`. If the limit cannot be checked: 503 and no lookup.
- **Errors:** 400 for an invalid number, 404 not found, 502 for FHIR errors or an unusable case, 504 for timeouts. There is no fallback to the static list.
- **Logs:** no case numbers, names or FHIR responses.

## Newest values

`POST /api/cases/newest-values` with `{"caseIds": [...]}` returns the newest vitals of up to 64 cases for the "Patient overview": the last 7 days per vital and source, and the last hour of the heart rate.

- **Off by default:** 404 `NOT_ENABLED`. Turned on in db_lord (`newestValues.enabled` in `gitops/apps/services/db-lord/values.yaml`), which reads the values from ClickHouse. Always off with `USE_MOCK_DATA=true`.
- **Check without data:** an empty list answers 200, 404 or 503 like any other request.
- **Errors:** a deleted case has the status `not_found`. 400 for an invalid list, 503 if db_lord or ClickHouse does not answer.
- **Cases:** the list of all cases is remembered for 5 minutes, and read again for a case that is not in it.
