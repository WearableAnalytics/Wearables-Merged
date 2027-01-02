# User Access

Admins manage accounts, roles and patient access in the Admin Console under `/admin/approvals`.

For the underlying Postgres schema, policy defaults and backend/Grafana enforcement, see [Access Control](../wearables-bff/access-control.md).

## Sections

| Tab | What admins can do |
|---|---|
| **Requests** | Approve or deny new registrations and pending role/admin upgrade requests |
| **Current users** | Change roles (Admin, Practitioner, Researcher, Practitioner + Researcher) or disable/re-enable accounts (admins cannot demote or disable themselves) |
| **Denied users** | Reopen a blocked account (**Unblock**, moves back to *Requests*) or permanently remove it (**Delete**, allowed only for denied accounts without grant-author history) |
| **Access & groups** | Switch the global patient access policy, review effective access per user, and manage groups and direct patient access |

## Access & Groups Overview

- **Patient access policy:** Shows the active policy (*Groups & direct access* or *All approved users (unrestricted)*). Switching policies requires opening **Change policy** and confirming the change in either direction
- **Effective access by user:** Live summary per approved user with role filter pills, search (by user, group or patient) and a *0 patients* warning filter when restricted mode is active
- **Access groups:** Collapsible group rows (**Expand all**/**Collapse all**, search, inline member/patient filters for larger groups) where members inherit access to all patients assigned to the group
- **Direct patient access:** Individual user-to-patient assignments independent of groups, with an optional expiry date (23:59 UTC)

## Offline Preview

Run `npx vite` inside `services/web` and open `http://localhost:5173/dev/admin-access` to test all four tabs interactively against in-memory mock data (supports `?tab=requests|users|denied|access` and **Reset mock data**).
