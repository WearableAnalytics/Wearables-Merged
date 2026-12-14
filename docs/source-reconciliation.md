# Source-aware observations and views (#118)

Branch `source-reconciliation` builds on `measurement-mapping` (#115). Numeric
mapping version `2.1.0` adds source provenance without changing the receipt API.

## Identity through the application

- The phone sends the native writing application ID as `sourceId`, its platform
  as `sourcePlatform`, and each native sample UUID as `sourceRecordId`. A native
  measuring-device ID is included when supplied by the health API. The collector
  installation remains `deviceInfo.deviceId` and authentication remains separate.
- A phone batch opts into `wearables-numeric/1` when writer and record IDs exist.
  Missing IDs use legacy upload identity. They are never replaced with an
  invented sample ID. Identified and legacy readings do not share one batch.
- The importer binds participant/case identity from the verified token and
  preserves the submitted collector. The Garmin adapter sends an explicit
  participant and known Garmin writer namespace. It does not invent a physical
  Garmin device ID or a native sample ID when the provider response lacks them.
- The Java mapper retains writer, platform, sample and measuring-device metadata
  in fields. A SHA-256 source key over platform/writer/device is a series tag.
  Per-record UUIDs remain fields, avoiding a series per sample. String IDs such
  as `00123` remain strings. Unknown source identity receives the `legacy` key.
- Read/export deduplication includes native source identity. Equal values from
  two sources survive. Copies of the same identified reading forwarded by
  another collector collapse. Changed content under the same source record ID
  remains visible and prevents a reconciled total. FHIR observations have stable
  distinct identifiers and Bundle IDs across sources.
- Reads accept the existing `device-id`/FHIR reference tags and the explicit
  `patient-id`/`patient_id` tags used by Domingo's analytics work. An explicit
  patient identity takes precedence over a legacy tag when filtering results.

## Per-metric policies

`GET /v1/measurements/reconciled` is served through the existing authenticated
extraction proxy. Require one `patient_id`, one `measurement`, and offset-bearing
`start`/`end` values. A request spans at most 31 days and 10,000 unique readings.
This endpoint is read-only and does not modify raw observations.

The versioned policy is `source-selection/1`:

| Numeric category | Policy |
| --- | --- |
| Instantaneous, including heart rate, HRV and basal metabolic rate | Separate source samples. No cross-source average or energy total is inferred. |
| Cumulative, including steps, distance and energy amounts | Sum nonoverlapping complete intervals within one explicitly selected source. |
| Duration, one sleep stage or one workout-duration metric at a time | Sum nonoverlapping complete intervals within one explicitly selected source. Parent/session reconciliation is #117. |
| Unknown or legacy source | Show available observations and identity status. Do not infer a combined total. |

Modes:

- `mode=separate` is the default. It reports every source separately and has no
  combined selection. The response includes names, writer/device IDs, counts,
  unit, status and reported interval coverage.
- `mode=select&source_key=...` uses exactly the named source for that metric.
- `mode=priority&source_priority=...&source_priority=...` uses the first available
  source in the requested order for the whole window. This order is an explicit
  caller choice, not a sensor-accuracy claim. It does not fill source gaps from
  lower-ranked observations or distribute step counts proportionally in time.

Overlapping intervals within a source, conflicting native records, mixed units,
missing interval metadata and records crossing the requested boundary return an
explicit status with no numeric total. Coverage describes the reported records,
not a guarantee that the source captured all activity. The input window does
not recover records whose start precedes the queried storage window.

HealthKit statistics and Health Connect Activity/Sleep priority aggregation are
different native strategies. This implementation selects the explicit raw-source
policy above. The app's separate `totalStepsToday` metadata is not mixed into
raw measurement totals. Direct Garmin and phone records retain separate writer
namespaces, even when they describe the same activity.

All existing measurement/CSV/FHIR routes accept an optional `source_key` filter.
The standard and six-minute dashboards group by source and include a Source
selector. Selecting All compares distinct source series. Dashboard sums are
views of stored records; use the policy endpoint for overlap/conflict checks.
Sleep hour displays use the stored minute unit and include canonical light sleep.

## Case dashboard calculations

The dashboard at `/cases/:caseId/dashboard` reads the existing case telemetry
route with practitioner or admin permissions. The BFF checks patient identity
after each tag lookup. A failed query or unreadable row fails the request so a
partial response cannot become a smaller total. **Latest** looks back 30 days.
Choose **Custom** for earlier dates. The export API, Grafana panels, ingestion
and stored measurements are unchanged.

- The cards, charts and table share one calculation per metric and source key.
  Two writers from one provider remain separate. Use the source filter to
  isolate one. Repeated copies with the same source record ID count once.
  A conflict blocks that series. Older unidentified samples can show a latest
  value, but cannot supply a source-specific total or comparison.
- For daily sums, add only nonnegative amounts in disjoint, positive-length
  intervals with a consistent unit. Adjacent endpoints are valid. Overlaps,
  missing metadata and intervals crossing the window or local midnight withhold
  the affected series and show the reason. No splitting or ranking is inferred.
  For example, 100 and 200 consecutive steps on the watch give 300. An overlapping
  phone reading of 90 remains a separate 90.
- Windows include the start and exclude the end. Dates use the displayed
  browser time zone. Daily cards show the latest reported date. A rolling
  seven-day range can touch eight dates. Counts show dates with readings,
  including partial dates. They cannot establish continuous wear.
- **Compare previous 14 days** requests history only on demand through the same
  case route. It needs one or more valid readings on each of the 14 calendar
  dates preceding the range, with the same source, metric and unit. Each day
  contributes its mean, last value or reported sum, depending on the metric.
  Missing dates are never filled with zero. Partial daily totals get no change
  indicator. Blood pressure pairs and sleep stage charts have no numeric
  comparison. The reference is descriptive and has no clinical thresholds.
- Source times represent the last recorded measurement in the selected window.
  The dashboard does not infer a device sync time.

### Local verification

Run `npm test` in both `services/web` and `services/backend/wearables-bff`,
then `npm run build` in the web project. Run
`uv run --frozen --group dev pytest -q` in `services/backend/extraction-service`.
These tests use synthetic inputs. The stage workflow runs the affected suites.
For a visual check, run `npm run dev:web` in the web project, open
`/dev/dashboard`, choose **Polar + Apple Health**, turn on the comparison and
check **Table** and **Activity** before and after selecting a single source.

## Verification and integration

Completed locally on 12 November 2026:

- 37 Flutter tests, 13 Java tests, 70 extraction/source-policy tests, four Garmin
  application tests, and an importer identity-boundary test passed.
- Cases include equal-valued distinct sources, native numeric-looking IDs,
  collector replacement, duplicate/conflicting IDs, overlapping intervals,
  legacy data, per-patient filtering, priority selection, size/time limits,
  interval boundaries, distinct FHIR Bundle IDs and dashboard source grouping.
- Follow-up checks cover finite-sum overflow, malformed legacy intervals,
  conflicting instantaneous IDs and scan limits even for mismatched patient
  results. The importer boundary test uses HTTP and works with both importer APIs.
  Mapper artifact tests create their own directories and do not depend on order.
- The original mapping checks and all declared numeric metrics also pass.
- A temporary local InfluxDB run verified source grouping including historical
  points without a source tag, and preserved native ID `00123` as a string.
  Its container and data were removed after the check.
- A detached integration checkout combined this work with `reliable-ingestion`
  and `ingestion-source-contract`. Thirty-three importer checks and the real
  PostgreSQL/Kafka/Java/Telegraf/InfluxDB test passed. The latter checked native
  writer/device/record identity, duplicate delivery, rejected unknown metrics,
  and a fractional light-sleep duration with its full interval.
- Tests use synthetic records. Physical provider synchronization and validation
  of platform-specific aggregation preferences require device testing.

When combining this branch with `reliable-ingestion`, apply the small
`ingestion-source-contract` follow-up too. It retains writer/device metadata in
the signed mapper input and accepts fractional duration fields. The reliable
journal supplies immutable-record admission and projection collision protection.
Plain main's older importer retains its earlier asynchronous delivery behavior.
The temporary combined check resolved four overlapping files deliberately:
keep the receipt-backed importer and its compatible wire model; include the
numeric/source normalizer in Mapper; and retain both test generations in the
Maven configuration. These integration resolutions are not a merge into main.
Interval resources now use the base Observation profile and activity category,
and every declared metric is checked by the HAPI validator.

Review this branch with Oskar's #116/#117 model changes, Domingo's patient tag,
and Philip/Arian's export work before integration. No schema or export policy
is silently changed on those other branches. Cloud/Kubernetes deployment
automation, credentials and release orchestration are outside this change.

References:
- https://developer.android.com/health-and-fitness/health-connect/aggregate-data
- https://developer.apple.com/documentation/healthkit/hkstatistics

## Grafana review follow-up on 15 November 2026

The mapper's `source-device-id` identifies the uploader. The FHIR
`device-id-reference=Patient/<id>` identifies the participant. The existing
production/local Telegraf processor derives a participant-only `device-id`
compatibility tag, so dashboards must not substitute the uploader tag.

Both patient dashboards now explicitly execute their raw InfluxQL queries.
Previously their stored query text included source filters/grouping, but
`rawQuery=false` made Grafana use older builder fields instead. The six-minute
builder also had reference-tag filters without the required `Patient/` prefix.
The builder's retained identity field now matches the compatibility tag; the
visible variable is labeled Participant ID. Existing panel layouts remain.

Verification: all 52 panel queries are checked for participant/source filters
and source grouping. An isolated Docker test runs the actual rendered Helm
Starlark processor and executes each dashboard's heart-rate/variable queries
against InfluxDB 2.7. It checks two participants using the same uploader,
separate sources, historical participant tags and historical records without
source keys. Both tests passed locally. A dedicated build-only workflow runs
these checks on PRs and shared stage/main changes. No real health data or
production Grafana configuration was read or changed.
