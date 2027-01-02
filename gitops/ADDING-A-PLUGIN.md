# Adding a plugin

A plugin is a Helm chart in its own repository of the WearableAnalytics organisation. It reads measurements from
Kafka and writes results back to Kafka. The platform installs it from one entry in the plugin list. The smallest
example is [`examples/plugin-hello`](../examples/plugin-hello). To write your own, copy the
[demo plugin](https://github.com/WearableAnalytics/wearables-plugin-demo), which has a calculation, a dashboard and a tutorial.

## 1. The entry

In [`gitops/setup/argocd/apps/values.yaml`](setup/argocd/apps/values.yaml):

```yaml
plugins:
  - name: hello
    title: Example plugin
    enabled: true
    repoURL: https://github.com/WearableAnalytics/Wearables-Merged.git
    revision: <full commit SHA>    # or a version tag of the plugin repository, e.g. v0.1.0
    path: examples/plugin-hello
    topics:
      - {name: hello-dlq, partitions: 1, retentionHours: 24}
```

This entry installs the example. It lives in the platform repository, which is public, so it needs only the Kafka
password from section 5. It reads the stored 7 days of measurements and writes `status` messages for real patients,
no results.

The topic `wearables-derived-v1` must exist before the first plugin is installed.

| Field | Rule |
|---|---|
| `name` | 2 to 39 lower case letters, digits and single `-`, not starting with `wearables` or `plugin`. No name may start with another plugin's name plus `-`, because rights and topics go by that prefix |
| `title` | Shown in Argo CD, above the plugin's analyses and on the settings page |
| `shortTitle`, `icon` | On the plugin's round button on the patient page: at most 14 characters, two words go on two lines, and one of the icons below. Default: `title`, shortened, and `activity` |
| `enabled` | `false` switches the plugin off (section 6). Default: `true` |
| `repoURL` | A repository of WearableAnalytics, with `https://` |
| `revision` | A version tag (`v1.2.3`) or a full commit SHA. Branches are refused |
| `path` | Directory of the chart in that repository |
| `topics` | Own topics. Names start with `<name>-`. Each needs `partitions` and either `retentionHours` or `cleanup: compact` |
| `internalTopics` | `true` for Kafka Streams: the plugin may create topics that start with `plugin-<name>-` |
| `dashboards` | Offered on the patient page (section 3). Each has `id`, `title`, `description` and optionally `days` (time range at first, default 30), `sameScale`, `page` and `static` (see section 3) and `icon` (`activity`, `book`, `calendar`, `day-night`, `heart`, `sleep`, `watch`, `wave`) |
| `api` | `true`: the plugin has settings, an export (section 4) or own pages (section 3) |
| `configRoles`, `exportRoles` | Who may change the settings, and who may export the results of all patients: `admin`, `practitioner`, `researcher`. Default: `[admin]`. `[]`: the plugin has none. Need `api: true` |
| `clickhouse` | `read`: a login that reads only the plugin's own results |

A mistake stops the rendering with a message that names the plugin and the field. Check before the pull request:

```bash
helm template apps gitops/setup/argocd/apps
```

## 2. What the platform creates

| Argo CD app | Source | Creates |
|---|---|---|
| `<name>-base` | [`gitops/apps/platform/plugin-base`](apps/platform/plugin-base) | Topics and Kafka user in `kafka`; namespace `plugin-<name>` with network rules, quota and default limits |
| `<name>` | the plugin's chart | The workloads in `plugin-<name>` |

Each plugin has its own Argo CD project, `plugin-<name>`, created from the same entry. Its chart can only create ConfigMaps, Deployments, StatefulSets,
Jobs, CronJobs, Services, ServiceAccounts, volume claims and PodDisruptionBudgets, and only from its own
repository into its own namespace.

Network rules: pods may reach Kafka on port 9095, DNS and each other. Only the BFF, Prometheus and pods of the same
plugin may reach them.

**Monitoring** is optional. Name a container port `metrics` and serve Prometheus text at `/metrics` on it: the platform's
Prometheus scrapes every such port of running pods in `plugin-*`, without an entry in the list. Keep it out of the
Service `<name>-api`, so users do not reach it through the BFF. The dashboard **Plugin monitoring** (folder Platform of
the administrators' Grafana) shows Kafka Streams metrics as the JMX exporter names them, and export jobs named
`plugin_export_jobs_active`, `_jobs_total{outcome}`, `_job_duration_seconds`, `_rows_read_total` and
`_quarantined_total{stage}`. Other metrics are dropped until the job `plugins` in the
[Prometheus config](apps/monitoring/prometheus/templates/configmap.yaml) keeps them. Argo CD does not deploy Prometheus:
a change there needs a `helm upgrade` of it.

**Load and delay** (`/admin/plugin-load` in the web interface, administrators only) shows for every plugin how many messages it
writes and how long they take. It needs nothing from the plugin but a right `computed_at_ns`. Dashboards for administrators only are
listed in `telemetryGrafana.adminDashboardIds` of the [Grafana proxy](apps/monitoring/grafana-proxy/values.yaml).

**Kafka rights are not enforced yet.** The access rules are in the chart, but Kafka authorization is off, so a logged-in
plugin can read and write every topic. `kafkaAuthorization: true` in the plugin list file adds the rules once
`kafka.authorization` is switched on in the Kafka chart.

The plugin's chart receives these values:

| Value | Content |
|---|---|
| `platform.pluginName` | Name for the `plugin` field of the results |
| `platform.kafka.bootstrapServers`, `.username` | Login with SASL_SSL and SCRAM-SHA-512 |
| `platform.kafka.passwordSecret`, `.caConfigMap` | `name` and `key` of the password and the CA certificate |
| `platform.kafka.groupId` | Consumer group. Further groups start with this name plus `-`. Kafka Streams: use it as `application.id` |
| `platform.kafka.inputTopic`, `.outputTopic` | `wearables-telemetry-v1` and `wearables-derived-v1` |
| `platform.imagePullSecret` | Name for `imagePullSecrets` |
| `platform.scopeId`, `.datasetId` | Results need both to appear in the patient dashboards |
| `platform.clickhouse.url`, `.user`, `.passwordSecret`, `.view` | Only with `clickhouse: read`. The view has the plugin's results and nothing else. Name the patient as in `SELECT … FROM <view>(patient = '<uuid>')`: only then ClickHouse does not read the results of the others. `'all'` stands for all patients |

Format of the results: `gitops/apps/platform/clickhouse-telemetry/derived-message.md`.

## 3. Dashboards

Every plugin with dashboards has its own round button on the patient page. It lists the dashboards of this plugin and opens the
chosen one for this patient; the open analysis offers only the other dashboards of the same plugin. Admins and practitioners see it. Write `title` and `description` for clinicians, with the usual clinical terms: the description is the question that the
dashboard answers, such as "How stable is the rhythm between days, and how fragmented within a day?"

**Comparing.** With `sameScale: true`, the open analysis has a switch "Fixed grid for comparing". It opens a second dashboard with
the uid `<id>-same-scale`, which the plugin has to ship too: the same panels, but with fixed axes and lines in 10 % steps, so that
two patients or two windows can be laid side by side. The `id` then has at most 29 characters. Generate both from one source.

**Explanations.** `static: true` is for a dashboard that explains terms or methods and shows no results, such as "Terms explained" with
the icon `book`. It is always the last entry of the menu and has no time range, no "Update every 30 seconds" and no fixed grid. Grafana removes `<svg>` from text panels;
an image `<img src="data:image/svg+xml;base64,…">` stays.

**Size.** Put every dashboard into its own ConfigMap, as chrono-wear and chrono-icu do. Argo CD cannot apply one larger than about 256 KB.

**Live.** Every open analysis without `static: true` has a switch "Update every 30 seconds". The plugin has to do nothing for it. An own page then gets
`platform-data` again and again: draw the new values and keep the view and the chosen options.

**Changed settings.** The view `analytics.grafana_plugin_changes` (filter with `plugin = '<name>'`) has the `config_change` messages of a plugin
(`analysis_id`, `setting`, `old_value`, `new_value`, `changed_at`), to mark them in the charts.

The chart puts the dashboards into a ConfigMap in its own namespace:

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ .Release.Name }}-dashboards
  labels: {wearables.dev/dashboard: "true"}
data:
  {{- (.Files.Glob "dashboards/*.json").AsConfig | nindent 2 }}
```

| In the JSON | Rule |
|---|---|
| `uid` | The `id` of the entry. Starts with `<name>-` |
| `title` | Not used by any other dashboard, also of other plugins: all are in the folder "Plugins", and Grafana loads nothing from a folder with two equal titles |
| Variable `DS_CLICKHOUSE` | Type `datasource`, value `wearables-telemetry` |
| Variable `deviceId` | The patient. The platform sets it |
| Queries | `analytics.grafana_derived(patient = ${deviceId:sqlstring})` with `plugin = '<name>'`. The view returns only patients that the user may see, and only the newest computation of a window |

- They always run in the Grafana on ClickHouse, whatever `telemetryBackend` says
- A sidecar next to Grafana collects the ConfigMaps. Later changes appear without a restart; the first dashboard of a new
  plugin restarts this Grafana once
- Say in the dashboard when there is no result and why, and that it is for research and not a diagnosis

**Own pages.** For what Grafana cannot draw, such as a 3D scene, an entry in `dashboards` can have `page: true` (needs
`api: true`, without `days` and `sameScale`). It then opens a page of the plugin instead of a dashboard. The Service
`<name>-api` answers:

| Path | Answer |
|---|---|
| `GET /page/<id>` | The page: one HTML file with all scripts, styles and pictures inside |
| `GET /page/<id>/data` | JSON for the patient in the header `X-Platform-Patient` |

- The page runs in a sandbox: it has no session, cannot call the platform and can load nothing. It sees only the data that
  the platform hands it. A sandbox cannot stop it from opening another address with this data, so review pages like other code
- The platform checks the role, the case token of the open patient, and that the user may see this patient in the dashboards
  (`telemetry.grafana_access_policy`: all approved staff, or individual grants). The plugin's ClickHouse
  login may read the plugin's results of all patients, so `/data` must return only those of `X-Platform-Patient`: hand this
  header to the view as `patient`
- It says `parent.postMessage({type: 'page-ready'}, '*')`. The platform answers with messages of the type `platform-data`
  that contain `theme` (`light` or `dark`), and `data` (the JSON from above) with `patient`, or `error`
- `patient` has the recorded `age` and `sex` (`female`, `male`), if known, for drawings. The plugin's server does not get them
- Accept only messages with `event.source === window.parent`
- Example: [`api`](https://github.com/WearableAnalytics/chrono-icu/tree/main/api) in chrono-icu

## 4. Settings and export

With `api: true` the plugin's chart has a Service `<name>-api` on port 8080. The BFF forwards
`/api/plugins/<name>/…` to it, after it checked login and role. The plugin gets the user's email in `X-Platform-User` and its
own public path in `X-Forwarded-Prefix`; it needs no login of its own. The page **Settings and export** in the web
interface is built from these answers:

| Path | Answer |
|---|---|
| `GET /config/schema` | Also for `exportRoles`, who choose the analysis to export from it. `{analyses: [{id, title, description, schema: {properties: {<setting>: {title, description, type, default, minimum, maximum, enum}}}}]}`. `x-advanced: true` puts a setting under "More settings"; `x-unit` is `h` or `share` (shown in percent) |
| `GET /config` | `{analyses: [{id, values, changedBy, changedAt}]}` |
| `PUT /config/<analysis>`, `DELETE /config/<analysis>` | Change the values, or go back to the defaults. Answers with the new state |
| `GET /config/changes` | `{data: [{changedAt, changedBy, analysis, setting, old, new}]}` |
| `GET /export/results.csv` | Query: `from`, `to`, `patient`, `analysis` |
| `GET /fhir/$export`, then `GET /fhir/export/<id>` | FHIR bulk export: 202 while it runs, then the list of files |

Changes take effect without a restart. Publish each one as a `config_change` message, so it is stored with the results.

## 5. Secrets

The entry does not contain secrets. These are sealed once per plugin, best in the same pull request as the entry.
General steps and `seal.sh check`: [`gitops/secrets/README.md`](secrets/README.md), section 5.

**Kafka password**, needed by every plugin. Kafka and the plugin run in different namespaces, so it is a Shared Value
with two targets, as for the ClickHouse connection. Add to `gitops/secrets/shared-values.yaml`:

```yaml
  PLUGIN_HELLO_KAFKA_PASSWORD:
    - kafka/plugin-hello-kafka/password
    - plugin-hello/plugin-hello-kafka/password
```

Add both Dev Secrets under `gitops/secrets/local/` with a dev-only value, then seal a random value:

```bash
openssl rand -hex 24 | ./gitops/secrets/seal.sh shared PLUGIN_HELLO_KAFKA_PASSWORD
```

The namespace `plugin-<name>` is created by `<name>-base`. Until it exists, the `secrets` application fails and retries.

**ClickHouse password**, only with `clickhouse: read`. The same procedure, with these two targets:

```yaml
  PLUGIN_HELLO_CLICKHOUSE_PASSWORD:
    - clickhouse/plugin-hello-clickhouse/password
    - plugin-hello/plugin-hello-clickhouse/password
```

**Read access to the repository**, only for private repositories. A Secret in `argocd`, for example `repo-plugin-hello`,
with the label `argocd.argoproj.io/secret-type: repository` and these keys:

| Key | Value |
|---|---|
| `type` | `git` |
| `url` | the `repoURL` of the entry |
| `project` | `plugin-<name>`, for example `plugin-hello` |
| `username`, `password` | any name, and a token that may only read the contents of this repository |

Use one Secret per repository. A credential for the whole organisation (`repo-creds`) would also be used for the
platform's own repository, and all applications would stop updating when its token expires.

**Read access to the images**, only for private images. A Secret `ghcr-pull` of type `kubernetes.io/dockerconfigjson`
in `plugin-<name>`, with a token that may only read packages.

`seal.sh` cannot set a label or a type. Seal these two with `kubeseal` directly, from a manifest that is not in the
repository, and list them under `production-only` in `shared-values.yaml`:

```bash
mkdir -p gitops/secrets/prod/argocd
kubeseal --cert gitops/secrets/sealed-secrets-cert.pem --format yaml < secret.yaml > gitops/secrets/prod/argocd/repo-plugin-hello.yaml
```

## 6. Switching off and removing

`enabled: false` and deleting the entry do the same:

| Removed | Kept |
|---|---|
| Workloads and the plugin's volumes | Stored results in ClickHouse |
| Kafka user, so the login stops working | The plugin's topics and their messages |
| Network rules, quota and limits | Namespace and sealed Secrets |
| Dashboards, settings page and ClickHouse login | |

- Deleting a `KafkaTopic` would delete its messages. The topics therefore carry `Prune=false,Delete=false`, and Argo CD
  leaves them alone. Switched on again, the plugin continues with them
- A topic that is only taken out of `topics` also stays. `<name>-base` then shows `OutOfSync` until the topic is
  deleted by hand: `kubectl delete kafkatopic <topic> -n kafka`
- Topics that Kafka Streams created (`plugin-<name>-*`) have no `KafkaTopic` and are never cleaned up. Delete them with
  the Kafka tools when a plugin is gone for good; the brokers have little disk space
