import base64
import hashlib
import json
import re
import secrets
from datetime import date, datetime, time, timezone, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, Any, Optional, List
from urllib.parse import urlencode
import httpx

from .base import BaseCloudProvider, attach_source_device_id, extract_device_model, keep_local_offset
from ..models import (
    IngestPayload,
    DeviceInfo,
    BatchInfo,
    Measurements,
    InstantaneousMeasurement,
    CumulativeMeasurement,
    DurationMeasurement,
    WaveformMeasurement,
    format_utc_offset,
)
from ..config import get_settings

# Only these paths on our configured AccessLink host are used for event retrieval.
DAILY_EVENTS = {
    "SLEEP": "users/sleep",
    "CONTINUOUS_HEART_RATE": "users/continuous-heart-rate",
    "ACTIVITY_SUMMARY": "users/activities",
    "NIGHTLY_RECHARGE": "users/nightly-recharge",
}


def _exercise_offset(exercise: Dict[str, Any]) -> Optional[int]:
    """Polar sends the exercise offset in minutes"""
    minutes = exercise.get("start_time_utc_offset")
    return minutes * 60 if isinstance(minutes, int) else None


class PolarProvider(BaseCloudProvider):
    """Polar AccessLink Cloud Provider
    Supports Polar OAuth 2.0 user authorization, mandatory AccessLink user registration (POST /v3/users), webhook ping processing and telemetry sync (sleep, continuous HR, exercises)
    """

    max_backfill_days: int = 28
    pre_auth_history_supported: bool = False

    @property
    def provider_name(self) -> str:
        return "polar"

    def is_connection_available(self, settings: Any) -> bool:
        return bool(settings.polar_cloud_available)

    def split_ingest_batches(self, payload: IngestPayload) -> List[Dict[str, Any]]:
        from ..polar_events import polar_batches

        return list(polar_batches(payload))

    def __init__(self, base_url: Optional[str] = None):
        self._settings = get_settings()
        self.base_url = base_url or self._settings.polar_api_base_url
        self.set_device_timezone(None)
        self.auth_url = self._settings.polar_auth_url
        self.token_url = self._settings.polar_token_url

    def _get_client_credentials(self) -> tuple[str, str]:
        settings = get_settings()
        client_id = settings.polar_client_id.strip()
        client_secret = settings.polar_client_secret.strip()
        if not client_id or not client_secret:
            raise ValueError("POLAR_CLIENT_ID and POLAR_CLIENT_SECRET must be set in the environment")
        return client_id, client_secret

    def _build_basic_auth_header(self, client_id: str, client_secret: str) -> str:
        raw = f"{client_id}:{client_secret}".encode("utf-8")
        return f"Basic {base64.b64encode(raw).decode('ascii')}"

    def generate_pkce_pair(self) -> tuple[str, str]:
        """Polar AccessLink uses standard OAuth 2.0. Return random state for compatibility"""
        verifier = secrets.token_urlsafe(32)
        return verifier, verifier

    def build_authorization_url(
        self,
        state: str,
        code_challenge: str,
        redirect_uri: Optional[str] = None,
    ) -> str:
        client_id, _ = self._get_client_credentials()
        effective_redirect = redirect_uri or get_settings().oauth_redirect_uri
        params = {
            "client_id": client_id,
            "response_type": "code",
            "scope": "accesslink.read_all",
            "state": state,
            "redirect_uri": effective_redirect,
        }
        return f"{self.auth_url}?{urlencode(params)}"

    async def exchange_code_for_token(
        self,
        code: str,
        code_verifier: str,
        redirect_uri: Optional[str] = None,
    ) -> Dict[str, Any]:
        client_id, client_secret = self._get_client_credentials()
        effective_redirect = redirect_uri or get_settings().oauth_redirect_uri

        headers = {
            "Authorization": self._build_basic_auth_header(client_id, client_secret),
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": effective_redirect,
        }

        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(self.token_url, data=data, headers=headers)
            response.raise_for_status()
            result = response.json()
            uid = str(result["x_user_id"])
            if not re.fullmatch(r"[1-9][0-9]*", uid) or not result.get("access_token"):
                raise ValueError("Incomplete Polar authorization")
            headers = {"Authorization": f"Bearer {result['access_token']}"}
            users = self.base_url.rstrip("/") + "/users"
            # Opaque, stable within our client. Do not send a study case identifier.
            member = hashlib.sha256(f"{client_id}:{uid}".encode()).hexdigest()
            registration = await client.post(users, headers=headers, json={"member-id": member})
            if registration.status_code == 409:
                registration = await client.get(f"{users}/{uid}", headers=headers)
            registration.raise_for_status()
            if str(registration.json()["polar-user-id"]) != uid:
                raise ValueError("Polar registration account mismatch")
            return result

    async def deregister_link(self, connection: dict) -> None:
        uid = connection["provider_user_id"]
        if not re.fullmatch(r"[1-9][0-9]*", uid):
            raise ValueError("Legacy Polar link has no verified user ID")
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.delete(
                f"{self.base_url.rstrip('/')}/users/{uid}",
                headers={"Authorization": f"Bearer {connection['access_token']}"},
            )
            if response.status_code not in (401, 404):
                response.raise_for_status()

    async def validate_credentials(self, credentials: Dict[str, Any]) -> bool:
        token = credentials.get("token") or credentials.get("access_token")
        if not token or not isinstance(token, str):
            return False
        return len(token.strip()) > 0

    async def fetch_telemetry(
        self,
        patient_id: str,
        credentials: Dict[str, Any],
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> IngestPayload:
        zone = self.zone
        end = end_time or datetime.now(timezone.utc)
        start = start_time or datetime.combine(end.astimezone(zone).date(), time.min, zone)
        if not start.tzinfo or not end.tzinfo or end < start or end - start > timedelta(days=7):
            raise ValueError("Use an offset-aware interval of up to seven days")
        if "mock_data" in credentials:
            return self._payload(patient_id, credentials["mock_data"], start, end)
        bundle = {"sleep": [], "continuous_heart_rate": [], "activity": [], "recovery": [], "temperature": []}
        day = start.astimezone(zone).date()
        last = (end - timedelta(microseconds=1)).astimezone(zone).date()
        async with httpx.AsyncClient(timeout=15) as client:
            token = credentials["token"]
            # Sleep and recovery filed the following morning can contain timestamps
            # inside this window. The timestamp filter below keeps only eligible rows.
            last_report = min(last + timedelta(days=1), datetime.now(zone).date())
            while day <= last_report:
                events = DAILY_EVENTS if day <= last else ("SLEEP", "NIGHTLY_RECHARGE")
                for event in events:
                    partial = await self._day_bundle(client, token, event, day)
                    for key, rows in partial.items():
                        bundle[key].extend(rows)
                day += timedelta(days=1)
            exercises = await self._get(client, token, "exercises")
            bundle["exercises"] = exercises or []
        payload = self._payload(patient_id, bundle, start, end)
        for category in ("instantaneous", "cumulative", "duration"):
            rows = getattr(payload.measurements, category)
            rows[:] = [row for row in rows if start <= self._record_time(row) < end]
        return payload

    async def fetch_day(self, connection, day):
        token = connection["access_token"]
        async with httpx.AsyncClient(timeout=15) as client:
            bundle = {}
            for event in DAILY_EVENTS:
                bundle.update(await self._day_bundle(client, token, event, day))
            exercises = await self._get(client, token, "exercises")
            bundle["exercises"] = [ex for ex in exercises or [] if ex["start_time"][:10] == str(day)]
        return self._payload(
            connection["patient_id"],
            bundle,
            datetime.combine(day, time.min, self.zone),
            datetime.combine(day + timedelta(days=1), time.min, self.zone),
        )

    def set_device_timezone(self, name):
        self.zone = ZoneInfo(name or self._settings.polar_device_timezone)

    def _timestamp(self, raw, offset_minutes=None):
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if value.tzinfo is None:
            if offset_minutes is not None:
                value = value.replace(tzinfo=timezone(timedelta(minutes=offset_minutes)))
            else:
                first = value.replace(tzinfo=self.zone)
                if first.utcoffset() != first.replace(fold=1).utcoffset():
                    raise ValueError("Polar device timestamp needs an explicit offset at a clock change")
                value = first
        return value.astimezone(timezone.utc)

    async def _get(self, client, token, path, *, params=None, missing_ok=True):
        response = await client.get(
            f"{self.base_url.rstrip('/')}/{path}",
            params=params,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        if response.status_code == 204 or (response.status_code == 404 and missing_ok):
            return None
        response.raise_for_status()
        return response.json()

    async def _day_bundle(self, client, token, event, day):
        data = await self._get(client, token, f"{DAILY_EVENTS[event]}/{day}")
        key = {
            "SLEEP": "sleep",
            "ACTIVITY_SUMMARY": "activity",
            "NIGHTLY_RECHARGE": "recovery",
            "CONTINUOUS_HEART_RATE": "continuous_heart_rate",
        }[event]
        bundle = {key: [data] if data else []}
        if event == "NIGHTLY_RECHARGE" and data:
            sleep = await self._get(client, token, f"users/sleep/{day}")
            if sleep:
                data["sleep_window"] = (sleep["sleep_start_time"], sleep["sleep_end_time"])
        if event == "SLEEP":
            temps = await self._get(
                client, token, "users/biosensing/skintemperature", params={"from": str(day), "to": str(day)}
            )
            bundle["temperature"] = temps or []
        return bundle

    async def fetch_event(self, connection, event, entity):
        self.set_device_timezone(connection.get("device_timezone"))
        token = connection["access_token"]
        async with httpx.AsyncClient(timeout=15) as client:
            if event == "EXERCISE":
                data = await self._get(client, token, f"exercises/{entity}", missing_ok=False)
                bundle = {"exercises": [data] if data else []}
            else:
                bundle = await self._day_bundle(client, token, event, date.fromisoformat(entity))
        now = datetime.now(timezone.utc)
        payload = self._payload(connection["patient_id"], bundle, now, now)
        m = payload.measurements
        rows = [*m.instantaneous, *m.duration, *m.cumulative]
        if rows:
            payload.batchInfo.collectionStart = min(self._record_time(row) for row in rows)
            payload.batchInfo.collectionEnd = max(
                getattr(row, "endTime", None) or getattr(row, "periodEnd", None) or self._record_time(row)
                for row in rows
            )
        return payload

    @staticmethod
    def _record_time(row):
        if isinstance(row, InstantaneousMeasurement):
            return row.timestamp
        if isinstance(row, CumulativeMeasurement):
            return row.periodStart
        return row.startTime

    def _payload(self, patient_id, bundle, start, end):
        now = datetime.now(timezone.utc)
        instantaneous_list, cumulative_list, duration_list, waveform_list = self._parse_polar_bundle(bundle)
        fallback_device = extract_device_model(bundle)
        for row in [*instantaneous_list, *cumulative_list, *duration_list]:
            meta = row.metadata or {}
            if row.localUtcOffset is None:
                # Offset-free Polar times were read in the zone of the device.
                row.localUtcOffset = format_utc_offset(self._record_time(row).astimezone(self.zone).utcoffset())
            row.sourceDeviceId = meta.get("device") or meta.get("device_id") or fallback_device
            identity = [
                row.type,
                row.sourceDeviceId,
                meta.get("exercise_id"),
                self._record_time(row).isoformat(),
            ]
            row.sourceRecordId = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        return IngestPayload(
            deviceInfo=DeviceInfo(
                platform="Polar",
                deviceId="cloud-connector:polar",
            ),
            batchInfo=BatchInfo(
                collectionStart=start,
                collectionEnd=end,
                lastSendTime=now,
            ),
            measurements=Measurements(
                instantaneous=instantaneous_list,
                cumulative=cumulative_list,
                duration=duration_list,
                waveforms=waveform_list,
            ),
            sourceName="Polar Flow Cloud",
            sourcePlatform="polar-flow",
            sourceId="polar-accesslink",
            participantId=patient_id,
            timestamp=now,
        )

    def _parse_polar_bundle(
        self, bundle: Dict[str, Any]
    ) -> tuple[
        List[InstantaneousMeasurement],
        List[CumulativeMeasurement],
        List[DurationMeasurement],
        List[WaveformMeasurement],
    ]:
        inst: List[InstantaneousMeasurement] = []
        cum: List[CumulativeMeasurement] = []
        dur: List[DurationMeasurement] = []
        wav: List[WaveformMeasurement] = []

        if "sleep" in bundle:
            s_inst, s_dur = self._parse_sleep(bundle["sleep"])
            inst.extend(s_inst)
            dur.extend(s_dur)

        if "continuous_heart_rate" in bundle:
            days = bundle["continuous_heart_rate"]
            for day in days if isinstance(days, list) else [days]:
                inst.extend(self._parse_continuous_hr(day))

        if "exercises" in bundle:
            e_inst, e_cum, e_dur = self._parse_exercises(bundle["exercises"])
            inst.extend(e_inst)
            cum.extend(e_cum)
            dur.extend(e_dur)

        for activity in bundle.get("activity", []):
            start = self._timestamp(activity["start_time"])
            end = self._timestamp(activity["end_time"])
            for field, metric, unit in [
                ("steps", "STEPS", "1"),
                ("distance_from_steps", "DISTANCE_DELTA", "m"),
                ("active_calories", "ACTIVE_ENERGY_BURNED", "kcal"),
            ]:
                if activity.get(field) is not None:
                    cum.append(
                        CumulativeMeasurement(
                            type=metric,
                            value=activity[field],
                            unit=unit,
                            periodStart=start,
                            periodEnd=end,
                            duration=int((end - start).total_seconds()),
                        )
                    )
        for night in bundle.get("recovery", []):
            for field, metric, unit in [
                ("hrv_samples", "POLAR_NIGHTLY_HRV_SAMPLE", "ms"),
                ("breathing_samples", "RESPIRATORY_RATE", "/min"),
            ]:
                for clock, value in (night.get(field) or {}).items():
                    # These clocks belong to an overnight session. Midnight alone cannot identify the date.
                    # Only process via a dated sleep window, see _day_bundle.
                    if "sleep_window" in night:
                        stamp = self._night_clock(clock, *night["sleep_window"])
                        if stamp is not None:
                            inst.append(
                                InstantaneousMeasurement(type=metric, value=value, unit=unit, timestamp=stamp)
                            )
        for temp in bundle.get("temperature", []):
            if temp.get("sleep_time_skin_temperature_celsius") is not None:
                inst.append(
                    InstantaneousMeasurement(
                        type="POLAR_SLEEP_SKIN_TEMPERATURE",
                        unit="Cel",
                        value=temp["sleep_time_skin_temperature_celsius"],
                        timestamp=self._timestamp(temp["sleep_date"] + "T00:00:00"),
                    )
                )
        return inst, cum, dur, wav

    def _night_clock(self, clock, start, end):
        begin, finish = datetime.fromisoformat(start), datetime.fromisoformat(end)
        candidates = {
            datetime.combine(d.date(), time.fromisoformat(clock), d.tzinfo).astimezone(timezone.utc)
            for d in (begin, finish)
        }
        matches = [t for t in candidates if begin <= t <= finish]
        return matches[0] if len(matches) == 1 else None

    def _parse_sleep(self, data: Any) -> tuple[List[InstantaneousMeasurement], List[DurationMeasurement]]:
        inst: List[InstantaneousMeasurement] = []
        dur: List[DurationMeasurement] = []

        nights = (
            data.get("nights", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        )

        for night in nights:
            if not isinstance(night, dict):
                continue

            start_str = night.get("sleep_start_time")
            end_str = night.get("sleep_end_time")
            if not (start_str and end_str):
                continue

            try:
                start_dt = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
                end_dt = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
            except Exception:
                continue

            total_seconds = (end_dt - start_dt).total_seconds()
            device_id = night.get("device_id")
            meta = {"provider": "polar", "device_id": device_id} if device_id else {"provider": "polar"}

            dur.append(
                DurationMeasurement(
                    type="SLEEP_IN_BED",
                    value=float(total_seconds) / 60.0,
                    unit="MINUTE",
                    startTime=start_dt,
                    endTime=end_dt,
                    durationMinutes=float(total_seconds) / 60.0,
                    metadata=meta,
                )
            )

            # Sleep stages: prefer Polar hypnogram dict[HH:MM, int] 
            hypnogram = night.get("hypnogram")
            polar_stage_map = {0: "SLEEP_AWAKE", 1: "SLEEP_REM", 2: "SLEEP_LIGHT", 3: "SLEEP_LIGHT", 4: "SLEEP_DEEP"}
            added_stage_blocks = False
            if isinstance(hypnogram, dict) and hypnogram:
                entries: List[tuple[datetime, int]] = []
                cur_date = start_dt.date()
                prev_t: Optional[time] = None
                for k, v in hypnogram.items():
                    try:
                        parts = [int(p) for p in str(k).split(":")]
                        t = time(parts[0], parts[1], parts[2] if len(parts) > 2 else 0)
                        val = int(v)
                    except Exception:
                        continue
                    if prev_t is not None and t < prev_t:
                        cur_date += timedelta(days=1)
                    entries.append((datetime.combine(cur_date, t, tzinfo=start_dt.tzinfo), val))
                    prev_t = t

                for i, (g_start, g_val) in enumerate(entries):
                    if i > 0 and g_val == entries[i - 1][1]:
                        continue
                    j = i + 1
                    while j < len(entries) and entries[j][1] == g_val:
                        j += 1
                    g_end = min(end_dt, entries[j][0] if j < len(entries) else end_dt)
                    stage_type = polar_stage_map.get(g_val)
                    if stage_type and g_end > g_start:
                        mins = round((g_end - g_start).total_seconds() / 60.0, 6)
                        dur.append(
                            DurationMeasurement(
                                type=stage_type,
                                value=mins,
                                unit="MINUTE",
                                startTime=g_start,
                                endTime=g_end,
                                durationMinutes=mins,
                                metadata=meta,
                            )
                        )
                        added_stage_blocks = True

            if not added_stage_blocks:
                for field, stage_type in (
                    ("light_sleep", "SLEEP_LIGHT"),
                    ("deep_sleep", "SLEEP_DEEP"),
                    ("rem_sleep", "SLEEP_REM"),
                    ("total_interruption_duration", "SLEEP_AWAKE"),
                ):
                    sec = night.get(field)
                    if isinstance(sec, (int, float)) and sec > 0:
                        mins = round(float(sec) / 60.0, 6)
                        dur.append(
                            DurationMeasurement(
                                type=stage_type,
                                value=mins,
                                unit="MINUTE",
                                startTime=start_dt,
                                endTime=end_dt,
                                durationMinutes=mins,
                                metadata=meta,
                            )
                        )

            # Sleep score
            sleep_score = night.get("sleep_score")
            if isinstance(sleep_score, (int, float)):
                score_meta = meta.copy()
                if "continuity" in night:
                    score_meta["continuity"] = str(night["continuity"])
                if "continuity_class" in night:
                    score_meta["continuity_class"] = str(night["continuity_class"])

                inst.append(
                    InstantaneousMeasurement(
                        type="POLAR_SLEEP_SCORE",
                        timestamp=end_dt,
                        value=float(sleep_score),
                        unit="1",
                        metadata=score_meta,
                    )
                )

        return inst, dur

    def _parse_continuous_hr(self, data: Any) -> List[InstantaneousMeasurement]:
        inst: List[InstantaneousMeasurement] = []
        samples = (
            data.get("heart_rate_samples", [])
            if isinstance(data, dict)
            else (data if isinstance(data, list) else [])
        )

        for sample in samples:
            if not isinstance(sample, dict):
                continue
            hr = sample.get("heart_rate")
            sample_time_str = sample.get("sample_time")
            if hr is None or not sample_time_str:
                continue

            stamp = sample_time_str if "T" in sample_time_str else f"{data['date']}T{sample_time_str}"
            sample_dt = self._timestamp(stamp)
            inst.append(
                InstantaneousMeasurement(
                    type="HEART_RATE",
                    timestamp=sample_dt,
                    value=float(hr),
                    unit="/min",
                    metadata={"provider": "polar", "source": "continuous_heart_rate"},
                )
            )

        return inst

    def _parse_exercises(
        self, data: Any
    ) -> tuple[List[InstantaneousMeasurement], List[CumulativeMeasurement], List[DurationMeasurement]]:
        inst: List[InstantaneousMeasurement] = []
        cum: List[CumulativeMeasurement] = []
        dur: List[DurationMeasurement] = []

        exercises = data if isinstance(data, list) else data.get("exercises", [])

        for ex in keep_local_offset(exercises, _exercise_offset, inst, cum, dur):
            if not isinstance(ex, dict):
                continue

            start_str = ex.get("start_time")
            if not start_str:
                continue

            try:
                start_dt = self._timestamp(start_str, ex.get("start_time_utc_offset"))
            except (TypeError, ValueError):
                continue

            # Duration can be ISO 8601 (e.g. PT43M18S, PT3600S) or seconds integer/float
            duration_val = ex.get("duration", 0)
            duration_sec = 0.0
            if isinstance(duration_val, (int, float)):
                duration_sec = float(duration_val)
            elif isinstance(duration_val, str):
                match = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$", duration_val.strip())
                if match:
                    h, m, s = match.groups()
                    duration_sec = float(h or 0) * 3600 + float(m or 0) * 60 + float(s or 0)
                else:
                    try:
                        duration_sec = float(duration_val.replace("PT", "").replace("S", ""))
                    except ValueError:
                        duration_sec = 0.0

            end_dt = start_dt + timedelta(seconds=duration_sec) if duration_sec > 0 else start_dt
            sport = str(ex.get("sport", "WORKOUT")).upper()
            device = ex.get("device")
            meta = {"sport": sport, "provider": "polar"}
            if ex.get("device_id"):
                meta["device_id"] = ex["device_id"]
            if device:
                meta["device"] = str(device)
            if "id" in ex:
                meta["exercise_id"] = str(ex["id"])

            if duration_sec > 0:
                dur.append(
                    DurationMeasurement(
                        type="WORKOUT_ELAPSED_TIME",
                        value=float(duration_sec) / 60.0,
                        unit="MINUTE",
                        startTime=start_dt,
                        endTime=end_dt,
                        durationMinutes=float(duration_sec) / 60.0,
                        metadata=meta,
                    )
                )

            # Distance
            distance = ex.get("distance")
            if isinstance(distance, (int, float)) and distance > 0:
                cum.append(
                    CumulativeMeasurement(
                        type="POLAR_WORKOUT_DISTANCE",
                        value=float(distance),
                        unit="m",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        metadata=meta,
                    )
                )

            # Calories
            calories = ex.get("calories") or ex.get("kiloCalories")
            if isinstance(calories, (int, float)) and calories > 0:
                cum.append(
                    CumulativeMeasurement(
                        type="POLAR_WORKOUT_ENERGY",
                        value=float(calories),
                        unit="kcal",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        metadata=meta,
                    )
                )

            # Heart rate average & max
            hr_info = ex.get("heart_rate")
            if isinstance(hr_info, dict):
                avg_hr = hr_info.get("average")
                max_hr = hr_info.get("maximum")
                if isinstance(avg_hr, (int, float)):
                    inst.append(
                        InstantaneousMeasurement(
                            type="POLAR_WORKOUT_MEAN_HR",
                            timestamp=end_dt,
                            value=float(avg_hr),
                            unit="/min",
                            metadata={**meta, "metric": "average_heart_rate"},
                        )
                    )
                if isinstance(max_hr, (int, float)):
                    inst.append(
                        InstantaneousMeasurement(
                            type="POLAR_WORKOUT_MAX_HR",
                            timestamp=end_dt,
                            value=float(max_hr),
                            unit="/min",
                            metadata={**meta, "metric": "max_heart_rate"},
                        )
                    )

        return inst, cum, dur
