# Web Frontend (`services/web`)

React + Vite app for clinicians, researchers, and admins.

## Routes

| Area | Route | What it does |
|---|---|---|
| Cases | `/`, `/cases/:caseId` | Case list, enrollment, QR onboarding links, notes |
| [Patient Dashboard](dashboard.md) | `/cases/:caseId/dashboard` | ECharts telemetry views + link to Grafana |
| [User Access](user-access.md) | `/admin/approvals` | Admin console for requests, active users, denied accounts and patient/group access |
| FHIR Diagnostics | `/admin/fhir-mappings` | Multi-pod mapper status, DLQ errors, LOINC search, `mapping.yaml` editor |
| API Access | `/researcher/api-access` | Scoped researcher tokens and export access |
| Dev Preview | `/dev/dashboard`, `/dev/fhir-mappings`, `/dev/admin-access` | Local mock views without backend login |

## Local dev

```bash
cd services/web
npm install
npx vite
```

Open `http://localhost:5173/dev/dashboard` for the offline mock dashboard or `http://localhost:5173/dev/admin-access` for the interactive Admin Console preview.
