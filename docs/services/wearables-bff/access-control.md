# Access Control

Patient-level authorization is stored in Postgres (`db_lord`) and enforced across `wearables-bff` and `grafana-proxy`. For the Admin Console UI walkthrough, see [User Access](../web/user-access.md).

## Structure

- **Roles & account status:** Accounts start as pending until approved by an admin (approved or denied). Roles (practitioner, researcher, admin) control which areas a user can open; **Admins always have unrestricted patient access**
- **Global policy (`telemetry.grafana_access_policy`):**
  - `patient_grants` (**Groups & direct access**, default for fresh deployments/resets): Non-admin users only see patients assigned to them directly or through a shared group
  - `approved_staff` (**All approved users (unrestricted)**): Every approved practitioner/researcher can access all patients. Existing clusters keep their stored mode until an admin switches it in the UI
- **Access groups (`telemetry.access_group*`):** Clinical or study groups (e.g. ICU, Cardiology, Sleep Study). Members automatically inherit access to all patients assigned to the group
- **Direct patient access (`telemetry.dashboard_grant`):** One-off user-to-patient assignments outside of groups, with an optional expiry date (23:59 UTC)

## Enforcement & APIs

- **Fail-closed checks:** `wearables-bff` enforces patient access across `/api/patients*`, `/api/cases*`, `/api/telemetry*`, `/api/telemetry/live` (including periodic revocation checks), `/api/clinical/*` (chat, scheduler, cohorts, rules, notifications) and `/api/extraction/*` (including researcher `Bearer wrt_...` API tokens). When a restricted practitioner enrolls a new hospital case, the patient is automatically assigned to that creator
- **Grafana & ClickHouse:** `grafana-proxy` validates `/embed`, `var-deviceId` and datasource queries in restricted mode (blocking the legacy datasource proxy endpoint), backed by the Postgres view `telemetry.grafana_grants` (union of active direct grants, group memberships and approved admins)
- **Control & Admin endpoints:** `db_lord` exposes `/control/access/*` (`policy`, `groups`, `grants`, `users/{id}/patients`) and `POST /control/users/{id}/delete`; `wearables-bff` proxies admin operations under `/api/admin/access/*` and `POST /api/admin/users/:userId/delete`
- **Bootstrap admins:** `CONTROL_BOOTSTRAP_ADMIN_EMAILS`/`ADMIN_EMAILS` is insert-only and seeds initial admins on a fresh database without overwriting later role or status changes made in the Admin Console
