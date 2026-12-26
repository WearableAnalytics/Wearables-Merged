# Google Health API v4 Setup & Webhooks

`GoogleHealthProvider` (`google_health`, also reachable via the app alias `fitbit`) connects to `https://health.googleapis.com` using OAuth 2.0 PKCE, `:reconcile` / `dataPoints` REST pulls (every 15 minutes), and optional notify-only webhooks (`POST /webhooks/google_health`).

## 1. Google Cloud Console (`wearables-platform`)

1. Enable **Google Health API** (`health.googleapis.com`) in **APIs & Services → Library**.
2. In **Google Auth Platform → Clients**, ensure `https://wearables.charite.de/cloud/callback` is registered as an authorized redirect URI for `GOOGLE_HEALTH_CLIENT_ID`.
3. In **Google Auth Platform → Audience**, publish the app to **In Production** (requires app name, support email, homepage URL, and privacy policy URL under **Branding**). While the app stays in **Testing** mode, Google expires OAuth refresh tokens after **7 days**; switching to **In Production** removes the 7-day expiry (up to 100 users without formal Google verification; formal verification is only needed for public/clinical rollout without the unverified-app prompt).

## 2. OAuth Scopes (`Google Auth Platform → Data Access`)

| Sensitivity | Scope | Description | Used by `cloud-connector` |
|---|---|---|---|
| Non-sensitive | `openid` | Associate profile with personal Google info | Active |
| Non-sensitive | `.../auth/userinfo.email` | Primary Google Account email address | Active |
| Non-sensitive | `.../auth/userinfo.profile` | Public personal profile info | Optional in GCP |
| Sensitive | `.../auth/googlehealth.settings.readonly` | Read Google Health settings | Active |
| Restricted | `.../auth/googlehealth.activity_and_fitness.readonly` | Read activity and fitness data | Active |
| Restricted | `.../auth/googlehealth.health_metrics_and_measurements.readonly` | Read health metrics and measurements | Active |
| Restricted | `.../auth/googlehealth.nutrition.readonly` | Read nutrition data | Active |
| Restricted | `.../auth/googlehealth.sleep.readonly` | Read sleep data | Active |
| Restricted | `.../auth/googlehealth.location.readonly` | Read workout GPS location data | Pre-approved for future use |
| Restricted | `.../auth/googlehealth.reproductive_health.readonly` | Read cycle/reproductive health data | Pre-approved for future use |
| Restricted | `.../auth/googlehealth.logged_symptoms.readonly` | Read logged symptoms | Pre-approved for future use |
| Restricted | `.../auth/googlehealth.mindfulness.readonly` | Read mindfulness data | Pre-approved for future use |
| Restricted | `.../auth/googlehealth.ecg.readonly` | Read ECG recordings | Pre-approved for future use |
| Restricted | `.../auth/googlehealth.irn.readonly` | Read irregular rhythm notifications | Pre-approved for future use |

## 3. Webhook Subscriber Setup (Optional)

Webhooks are optional on top of the 15-minute REST sync. Google sends notify-only pings (`healthUserId`, `dataType`, `intervals`) with `Authorization: Bearer <GOOGLE_HEALTH_WEBHOOK_SECRET>`, which trigger scoped REST pulls.

1. Generate a random secret and seal it into `cloud-connector/cloud-connector-secrets` (`GOOGLE_HEALTH_WEBHOOK_SECRET`), then deploy/restart `cloud-connector`:

   ```bash
   SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(64))")
   printf '%s' "$SECRET" | ./gitops/secrets/seal.sh set cloud-connector/cloud-connector-secrets GOOGLE_HEALTH_WEBHOOK_SECRET
   ```

2. Once `https://wearables.charite.de/cloud/webhooks/google_health` is reachable, register the subscriber once via `gcloud` (this hands the secret to Google and triggers the `{"type": "verification"}` handshake):

   ```bash
   PROJECT=$(gcloud projects describe wearables-platform --format='value(projectNumber)')
   TOKEN=$(gcloud auth print-access-token)

   curl -X POST \
     "https://health.googleapis.com/v4/projects/${PROJECT}/subscribers?subscriberId=wearables" \
     -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" \
     -d "{
       \"endpointUri\": \"https://wearables.charite.de/cloud/webhooks/google_health\",
       \"subscriberConfigs\": [{
         \"dataTypes\": [\"steps\", \"distance\", \"active-energy-burned\", \"heart-rate\", \"daily-resting-heart-rate\", \"heart-rate-variability\", \"oxygen-saturation\", \"daily-oxygen-saturation\", \"daily-respiratory-rate\", \"sleep\", \"exercise\"],
         \"subscriptionCreatePolicy\": \"AUTOMATIC\"
       }],
       \"endpointAuthorization\": { \"secret\": \"Bearer ${SECRET}\" }
     }"
   ```

3. Manage an existing subscriber with `GET .../subscribers`, `PATCH .../subscribers/wearables?updateMask=endpointUri`, or `DELETE .../subscribers/wearables`.
