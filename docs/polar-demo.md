# Polar 360 study demo

Link the Wearables app to the participant’s study. In **Account → Data sources**, **Bluetooth → Polar 360** pairs the band directly with Wearables. **Connect cloud provider → Connect Polar Flow** links the participant’s Flow account. Active Flow accounts appear under **Active cloud connections → Polar Flow** for imports and account management. The study accepts one Polar acquisition method per participant.

| Path | What the participant does | What the study receives |
| --- | --- | --- |
| Automatic Bluetooth sync | Scan, choose **Auto sync** on the band, select the metrics and approve the study destination once. | Up to 17 selected measurements from band history, including pulse, temperature, activity, training and sleep. The band retains readings between connections. See the coverage table below for timing. |
| Manual live Bluetooth capture | Expand **Manual live recording**, choose one sensor (heart rate, skin temperature or pulse interval), tap **Start live recording** when sharing is enabled, or scan and tap the band name. Record with the app open, then review and share or discard. | A short session collects ten readings of one metric. A longer session allows up to 300. Heart rate uses the Bluetooth Heart Rate Service. The other two use Polar Measurement Data, subject to the device's advertised capabilities. The phone shows a receipt and checks storage. Unsent readings live only on the recording screen. |
| Polar Flow | Sync the band with Polar Flow and authorize the account. Under **Account → Active cloud connections**, open **Send historical data** for Polar Flow. Pick a range or **Choose a specific day**. | Available AccessLink readings. Automatic cloud notifications require a configured public webhook. |
| Phone health store | In Polar Flow, enable Apple Health or Health Connect. Allow the categories wanted in both apps and use the existing Wearables health-store sync. | The intersection of what Flow exports and what the existing platform importer supports. Flow exports workout HR through both bridges. Avoid overlapping recording paths when comparing counts. |

## Set up a new Polar 360 in Wearables

1. Link Wearables to the intended study. Plug the new band into a powered charger, keep it near the phone, then open **Account → Data sources → Bluetooth → Polar 360 → Scan for Polar**.
2. Choose **Auto sync** to set up the band and then review sharing, or **Set up band** for device setup alone. Accept the phone's Bluetooth pairing prompt. An already configured band keeps its settings.
3. Enter the physical settings Polar uses for activity and sleep. Review the selected band and tap **Save settings to this band**. Wearables sets local and UTC time and writes the Polar user identifier and physical profile. It verifies both files over Bluetooth. The profile is held in memory on the phone while setting up and stays on the band; Wearables does not send it to the study. No Polar account or AccessLink client is used.
4. Automatic study uploads need a separate grant for the selected metrics and destination. A reset or changed band setup requires a new grant. Old app versions' grants also require one-time confirmation on upgrade.

The implementation follows the [Polar first-time-use protocol](https://github.com/polarofficial/polar-ble-sdk/blob/3caa1af/documentation/FirstTimeUse.md). Wearables requests a synchronization session before writing. If the phone disconnects partway through, it can recognize a setup it began on this phone and retry. Wearables never resets the band. Firmware management and Polar Flow cloud services are separate from this setup.

On 2026-11-22, Wearables paired with a factory-reset Polar 360 on an iPhone 16 Pro Max and wrote a fictitious user profile over encrypted Bluetooth. Polar Flow’s Bluetooth access was disabled during setup. An independent reader using the official Polar BLE SDK 8.6.0 read all ten settings directly from the band and matched them to the test inputs. The Wearables setup code then resumed its pending setup, verified both files and reported the band as configured. This check covered device setup. The measurements and Grafana checks below were separate runs.

On the tested firmware, a factory-state user file contained a modification timestamp before it had a user identifier. The band also omitted optional milliseconds when saving its setup marker and added derived fields to its physical profile. Wearables checks the stored identifier, timestamp to the available precision and every entered profile value. The Flutter suite passed 67 tests, including interrupted setup, existing bands, firmware-normalized readback and missing profile values. The Android arm64 debug APK built from the same mobile code. First-time setup on a physical Android device remains to be verified.

Rotating red LEDs while off the charger can indicate discovery or a clock that needs synchronizing after a restart. They do not confirm a factory reset. If the band was reset, check for its previous entry in the phone’s Bluetooth settings. Remove that entry if present, then initiate pairing in Wearables. See [Polar’s LED guide](https://support.polar.com/e_manuals/polar-360/polar-360-flow-user-manual-english/leds.htm) and [reset instructions](https://support.polar.com/e_manuals/polar-360/polar-360-flow-user-manual-english/reset.htm).

## Switching sources and local setup

Disconnect the selected source before choosing the other. Disconnecting Flow calls the server and deregisters the study link. An unsuccessful disconnect keeps Bluetooth unavailable. An unfinished browser sign-in can be cancelled; its callback then cannot activate Flow. A confirmed Bluetooth selection and the separate on-device measurement consent are both required for automatic band reads. On upgrade an existing Flow link stays selected. A previous Bluetooth grant requires fresh consent. Switching keeps accepted readings and receipts.

The connector stores the selection alongside the participant’s cloud connection in its existing persistent single-process store. The authenticated endpoint uses GET /polar/source to return the selected mode, PUT to select Bluetooth, and DELETE with the current selection ID to release Bluetooth or cancel a pending login. Returning to Bluetooth issues a new ID. The importer checks this ID for both live and historical Bluetooth uploads before accepting them. An upload already admitted can finish. An unavailable source service leaves the upload unconfirmed and retryable. The choice applies to the participant’s direct Polar routes. Phone health-store imports have separate consent and can include overlapping third-party readings.

For local testing, use the [Compose setup](https://github.com/WearableAnalytics/Wearables-Merged/blob/main/deploy/local/README.md), a local study token and a trusted HTTPS gateway reachable from the phone for both the importer and the cloud connector. The connector is required for Bluetooth selection even without Polar cloud credentials. For Flow credentials, callback and optional public webhook, see the [connector setup](services/cloud-connector/configuration.md).

## Physical demonstration

1. Link the app to a synthetic study case. Open **Account → Data sources → Bluetooth → Polar 360 → Manual live recording**, choose a metric, then use **Start live recording** or scan and tap the band name. Verify that readings arrive. Skin temperature uses °C. A pulse interval is the time between two detected pulse beats, in milliseconds.
2. Review the captured values and destination. Tap **Share** once, record the receipt ID, then use **Check storage status** until the confirmed count equals the number of readings. If acceptance is temporarily unavailable, leave this screen open to retry the same recording.
3. In the dashboard, open the same participant and recording time. Check that the points fall in the recording window and compare the values and units with the reviewed capture. Record the platform, model, firmware and counts for the demo report.
4. For history, sync to Flow first. Import a date with known data and compare stored values with Flow. Additional categories with no observations for that day can validly return zero.

## Verification

Run `flutter test` in the mobile app, `pytest -q` in the cloud connector, `mvn test` in the mapper and `python3 scripts/sync-measurement-mapping.py --check` at the repository root. Connector tests cover link recovery, source switching, callback handling and event delivery. Hardware sign-off requires a physical BLE connection, the actual Polar consent flow, and checking real stored results against the source values on both platforms.

### Local verification record, 2026-11-21

- The mobile suite passed 46 tests, including Bluetooth packet parsing, upload identity on both platform paths, and the category selection required before authorization. The new Dart files passed static analysis.
- The connector suite passed 9 tests. The mapper passed 23 tests, including validation of each declared measurement with its canonical unit. The three local stack configuration tests also passed.
- Three connected tests ran against isolated PostgreSQL, Kafka, the Java FHIR mapper, Telegraf and InfluxDB. Synthetic Bluetooth input for each phone platform and a synthetic Flow day containing all 17 measurement types reached storage. Replaying the same upload reused its receipt.
- The iOS debug build compiled for a device without code signing. The Android arm64 debug APK also built with Flutter 3.47.9. Pairing, physiological values, Polar authorization with a registered client and a real Android phone remain hardware/demo checks.

Polar publishes the device services in the [360 manual](https://support.polar.com/e_manuals/polar-360/polar-360-user-manual-english/manual.pdf) and the cloud schemas in the [AccessLink documentation](https://www.polar.com/accesslink-api/).

### Physical iPhone check, 2026-11-22

- The physical Polar 360 completed first-time setup in Polar Flow, paired to an iPhone 16 Pro Max and ran firmware 6.2.101. The iPhone captured ten live Bluetooth heart-rate readings while the band was worn. All ten reached the local InfluxDB through the importer and FHIR pipeline. The receipt and independent storage query agreed.
- The signed app running its regular Home screen retained the receipt and its ten confirmed readings after relaunch. On the phone open **Home → Upload history**. It displays the last saved confirmation offline. Refreshing status and sharing new readings require a valid study link and connectivity.
- In the normal Wearables web application open the authorized case and select **General data**. Its existing Grafana dashboard shows the heart-rate chart. **Stored readings** shows individual timestamps, values, units and sources. The hardware check used a private local case. For presentations, use a separate case with readings approved for display, or label a synthetic dataset explicitly.
- To revisit a short capture, bookmark `/cases/<case-id>?from=<epoch-ms>&to=<epoch-ms>` with the recording interval. The page expands the range to whole minutes. The uploaded points remain available after removing the band, subject to the InfluxDB retention policy. Keep the local Docker data volumes and run the stack to serve the dashboard.
- The mobile suite passed 48 tests and the connector suite passed nine. A real Android phone and a Polar-authorized history import are still outstanding. The eight history categories above were tested with fixtures. The ten physical readings establish the Bluetooth heart-rate path on iOS.

### Direct Bluetooth sensor verification, 2026-11-22

The same Polar 360 and iPhone sent two additional recordings through the regular Wearables app. The importer accepted each upload. The phone received storage confirmation for all ten skin temperature readings and all ten pulse intervals. Independent InfluxDB queries found ten distinct records for each metric. The case dashboard displayed both series under **General data** in the capture time window.

The initial band setup used Polar Flow. The subsequent Bluetooth measurements required the linked study app, Bluetooth permission, and a reachable study backend for sharing. They used neither Apple Health nor a Polar cloud session. Removing the band after confirmed upload leaves the stored measurements available for the configured retention period. This manual live mode excludes direct raw accelerometry and optical waveforms. The separate automatic path reads band history. The new streams have been tested on physical iOS hardware. Physical Android verification remains open. The mobile suite passed 50 tests, Dart analysis passed for the changed recording code, and both Grafana regression tests passed against the local test stack.

### Automatic daily use

The participant opens **Account → Data sources → Bluetooth → Polar 360 → Scan for Polar → Auto sync**, reviews the band, destination and categories, then enables sharing. **Turn off** stops future uploads. A changed study credential requires fresh opt-in. Users can revisit accepted batches under **Upload history** and refresh the storage status. Direct sync uses Bluetooth and the study endpoints. Flow is a separate selectable route.

The band records at its own cadence. Wearables reads the 360's stored automatic samples and daily skin-temperature files over read-only Polar file transfer on app launch/resume, every five minutes while the app is active, and when the OS schedules the existing background fetch. The OS controls background opportunities. An unreachable phone or backend delays uploads until a later connection. Force-quitting the app can require reopening it. Catch-up is limited by what the device retains. Sharing never erases data from the band. Configure the band clock to match the phone at enrollment; after a time-zone change the app requests a new opt-in to avoid reinterpreting wall-clock timestamps.

Each outgoing batch is bounded, repeatable and scoped to the enrolled destination. The app checks the active grant again before sending and retrying. Confirmed file prefixes let appends resume without resending older points; changed inputs go through the importer's record identity checks. Consent and checkpoint storage contains no raw measurement payloads. A server receipt confirms acceptance, and the separate storage check confirms downstream delivery.

On a physical Polar 360 and iPhone, nine automatic uploads after opt-in produced 807 distinct records with downstream storage confirmation. The local dashboard's InfluxDB source contained four heart-rate readings, 799 pulse intervals and four skin-temperature readings for that participant and window. To test catch-up, we suspended the iPhone app for 56 seconds while the band continued recording. Nine readings with timestamps inside that interval first reached the importer after the app resumed. All nine received storage confirmation without manual sharing.

The Flutter suite passed 56 tests, and the Android arm64 debug APK built from the same source. A physical Android test, a walk out of Bluetooth range and a multi-day test of OS-scheduled background execution remain open.

### Polar 360 automatic measurement coverage and case demo (2026-11-22)

An enrolled participant can set up a Polar 360 in Wearables over Bluetooth. An existing participant can open **Account → Data sources → Bluetooth → Polar 360 → Manage measurements** to change the selection. Removing a category excludes it from subsequent automatic syncs. Re-enabling it sets a fresh start time. Each newly enabled category starts at its own consent time. An older grant keeps its original categories and checkpoints. Uploads go to the enrolled study endpoint.

| Band history | Measurements read automatically | When to expect them |
| --- | --- | --- |
| Automatic samples and skin-temperature history | Heart rate, pulse intervals, skin temperature | As the band writes samples and the app gets a sync opportunity. These three signals have been observed reaching storage from a worn Polar 360 and a physical iPhone. |
| Activity samples (ACT) | Step counts per interval and activity intensity in MET | After the band writes the interval. On the worn band, both types reached InfluxDB automatically after opt-in. The case dashboard queries returned a daily step total and a time series of activity intensity. Only intervals within the category's sharing window are eligible. |
| Daily summary (DSUM) | Activity distance, activity calories and basal calories | After a complete local calendar day covered by consent. Distance has no associated sport. The demo band was configured with a fictitious physical profile, which affects estimates such as calories. |
| Finished training session (E) | Elapsed training time and workout energy | After the band records a session with an end time. Energy is included when present. |
| Sleep results (SLEEP) | Time asleep, light, deep, REM and awake phases | After the device generates the sleep result. Time asleep sums recognized sleeping phases. |
| Nightly recovery (NR) | Nightly mean HRV (RMSSD) and breathing rate derived from the mean respiratory interval | After the band supplies a recovery result and its matching sleep window. |

For a running demonstration choose **General data → Live 30 min** or open the authorized case with `?live=1`. The graph refreshes every minute and marks individual heart-rate measurements. For a later presentation bookmark the same case with a fixed `?from=<epoch-ms>&to=<epoch-ms>` covering the recording. **Activity Intensity** charts band-reported MET, and **Recent Workouts** includes elapsed time and workout energy. Under **Stored readings**, inspect individual measurements, including metrics without a dedicated chart. An iPhone sync in the foreground is scheduled every five minutes; band file updates and iOS background scheduling have their own cadence.

Local verification covered 72 Flutter tests, 24 Java mapper tests, two dashboard tests against disposable InfluxDB (including Polar sleep-stage queries), the web production build and the Android arm64 build. On each mobile platform contract, synthetic samples covering all 14 added measurements produced 18 confirmed observations through the local importer, Kafka, mapper, Telegraf and InfluxDB. An exact retry reused the receipt. Fixtures used a separate participant from the physical-device demo. Physical Android, a completed workout, a full consented calendar day and overnight wear still need device verification.


### Sharing indicators on the phone

**Linked to your study** confirms enrollment on Home. **Bluetooth devices** opens the same device list as **Account → Data sources → Bluetooth**. The Bluetooth list and the Polar Flow account page both read the participant’s current selection from the connector. When offline it offers a refresh and keeps switching unavailable. The linked Flow account uses the shared cloud history dialog for range and calendar-day imports. Direct Bluetooth opens the band setup and shows the last successful read, the current measurement consent and any pause. Apple Health and Health Connect keep their own sharing setting.

**Manual live recording** selects one stream per recording. **Auto sync** has a separate multi-select review for band-history metrics. **Upload history** shows local receipts and can refresh their processing status. Previously confirmed counts remain available offline.

The source-selection regression tests cover both entry points, switching and cancellation, failed disconnection, late OAuth callbacks, restored selections, old Bluetooth grants and importer admission.

### Local source-selection verification, 2026-11-30

The mobile suite passed 81 tests, the connector passed 41, the importer passed 80 with an isolated PostgreSQL database, and the mapper passed 24. In a separate test with the built connector and importer images, a synthetic Bluetooth reading received HTTP 202 and a durable receipt. After releasing Bluetooth, the old selection received HTTP 409. Starting Flow sign-in blocked Bluetooth, and the original receipt remained readable. Existing Flow account recognition was checked read-only on the local demo stack. The source-switch test used synthetic data; it did not alter the participant’s live Flow link.

### Account navigation update

The Data sources section groups direct band pairing under Bluetooth and account linking under the existing cloud providers. Opening either entry checks the current selection without enabling sharing. If the other method is already active, Wearables provides a link to manage it. Regression tests exercise both routes, cancelling and confirming a disconnect, and an offline status check.


### Shared cloud history verification, 2026-11-30

Build 19 uses the Account history controls shared by the cloud providers. Polar offers 7 or 28 days and a calendar-day picker. The backend checks the current Flow link before accepting a batch. The Bluetooth entry, its consent and its pairing flow are independent of cloud history.

The connected regression test used a synthetic Flow account with the real mapper, Kafka, Telegraf and InfluxDB. It checked all 18 fixture observations using the dashboard’s stored-readings query and repeated the request to verify replay behavior. A separate authorized local import from an actual Flow account returned eight readings. The dashboard query returned all eight under the same case and Flow source. The mobile suite passed 86 tests, and the connector suite passed 58 with the connected test stack enabled. The Android arm64 APK built and the signed iOS build was installed on a physical iPhone. Signed notification handling has local test coverage. Live delivery from Polar over public HTTPS and a physical Android test remain open.
