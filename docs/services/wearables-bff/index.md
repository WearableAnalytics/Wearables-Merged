# Wearables BFF (`wearables-bff`)

Node.js/Express Backend-for-Frontend for accounts, magic-link login, patient/group access control, study cases, QR JWTs and live telemetry SSE streams.

## Sections

- **[Access Control](access-control.md):** Roles, global policy modes, access groups, direct patient access and enforcement across BFF/Grafana
- **[Hospital FHIR Server](hospital-fhir.md):** Case lookup and hospital FHIR integration
- **[Demo Patients](demo-patients.md):** Demo/mock patient setup

## Email Delivery (SMTP)

`wearables-bff` sends magic-link and approval emails over SMTP (`nodemailer`). Setting `SMTP_HOST` in production enables delivery and turns off `ALLOW_OPERATOR_MAGIC_LINK_LOGGING`. `BREVO_API_KEY` is only kept as a fallback when `SMTP_HOST` is not set.

| Variable | Description | Default |
|---|---|---|
| `SMTP_HOST` | SMTP hostname (`disabled` turns delivery off) | none |
| `SMTP_PORT` | SMTP port | `587` |
| `SMTP_SECURE` | Implicit TLS (`true`/`false`) | `true` on port `465`, else `false` |
| `SMTP_USER`, `SMTP_PASS` | Optional SMTP credentials (both required if used) | none |
| `MAILER_FROM_EMAIL` | Sender address | `noreply@wearables.charite.de` (from `values.yaml`) |

### Current Setup

Outbound SMTP (ports 587 and 465) is blocked by the cluster firewall. `gitops/secrets/prod/wearables-bff/wearables-bff-secrets.yaml` seals `BREVO_API_KEY` (HTTPS over port 443) and a temporary `MAILER_FROM_EMAIL` override (`secretRef` overrides `configMapRef` in `deployment.yaml`)

### Switching to Charité SMTP

No code changes are needed to switch to Charité SMTP:

1. Seal the new `SMTP_HOST`, `SMTP_PORT`, and (if needed) `SMTP_SECURE` into `gitops/secrets/prod/wearables-bff/wearables-bff-secrets.yaml` with `./gitops/secrets/seal.sh set wearables-bff/wearables-bff-secrets <KEY>`
2. Update `SMTP_USER` and `SMTP_PASS`, or remove both with `./gitops/secrets/seal.sh delete ...` if the Charité relay does not require auth
3. Delete the temporary `MAILER_FROM_EMAIL` (and `BREVO_API_KEY` if unused) from `wearables-bff-secrets` so `noreply@wearables.charite.de` from `gitops/apps/services/wearables-bff/values.yaml` is used again
4. Push for Argo CD to sync, optional restart the deployment


