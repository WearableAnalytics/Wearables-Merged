# Patient Overview

Shows the newest vitals of several patients at once, one tile each, and how old every value is. It is not live monitoring.

!!! note "Switched off by default"
    The button on `/overview` appears only if `newestValues.enabled` is `true` in `gitops/apps/services/db-lord/values.yaml`. The values always come from ClickHouse. The preview below works without it.

![Patient overview with twelve invented patients](../../assets/patient-overview.png)

*All patients and values in this picture are invented.*

## Use

1. **Patient overview:** the button next to the search on `/overview` opens it
2. **Settings:** choose up to 64 patients and their order. The choice is remembered in this browser
3. **Show patients:** opens the view. A click on a tile opens the patient's dashboard

## Read a tile

| What you see | Meaning |
|---|---|
| Green, cyan, yellow, violet, red | Heart rate, SpO₂, breathing, temperature, blood pressure |
| Grey value | Older than 1 hour |
| Vital is missing | No value in the last 7 days |
| Line next to the heart rate | The last hour, from left to right. A gap means that readings are missing |
| Device name next to a value | This value comes from another device than the first one |

- The newest reading counts. Averages, such as the heart rate from WHOOP and Withings, are left out
- **Update every minute** can be switched off. **Update now** then asks for new values. Ages keep counting either way
- **Connection lost** means that the last update failed. The old values stay
- Blood pressure does not appear with real data yet, because the mapper does not store it

## Try it

```bash
cd services/web
npm install
npm run dev:web
```

Open `http://localhost:5173/dev/patient-overview`. No login or backend is needed. The settings there also offer other numbers of patients and states such as a lost connection.
