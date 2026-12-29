import base64
import hashlib
import logging
import math
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional
from urllib.parse import urlencode

import httpx

from .base import (
    BaseCloudProvider,
    WebhookPullTarget,
    attach_source_device_id,
    extract_device_model,
    keep_local_offset,
)
from ..config import get_settings
from ..models import (
    BatchInfo,
    CumulativeMeasurement,
    DeviceInfo,
    DurationMeasurement,
    IngestPayload,
    InstantaneousMeasurement,
    Measurements,
    WaveformMeasurement,
)

logger = logging.getLogger(__name__)


def _parse_number(value: Any) -> Optional[float]:
    """Parses JSON numbers and Protobuf int64 numeric strings (e.g. '62') into floats"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            num = float(stripped)
            return num if math.isfinite(num) else None
        except ValueError:
            return None
    return None

GOOGLE_HEALTH_SCOPES = (
    "openid",
    "email",
    "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly",
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly",
    "https://www.googleapis.com/auth/googlehealth.nutrition.readonly",
    "https://www.googleapis.com/auth/googlehealth.sleep.readonly",
    "https://www.googleapis.com/auth/googlehealth.settings.readonly",
)

SLEEP_STAGE_MAP = {
    "DEEP": "SLEEP_DEEP",
    "LIGHT": "SLEEP_LIGHT",
    "REM": "SLEEP_REM",
    "AWAKE": "SLEEP_AWAKE",
    "OUT_OF_BED": "SLEEP_AWAKE",
}


def _to_rfc3339(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def _parse_rfc3339(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _local_offset(point: Dict[str, Any]) -> Any:
    """Local offset of a data point: interval.startUtcOffset or sampleTime.utcOffset"""
    for data in point.values():
        if not isinstance(data, dict):
            continue
        interval, sample = data.get("interval"), data.get("sampleTime")
        if isinstance(interval, dict) and interval.get("startUtcOffset") is not None:
            return interval["startUtcOffset"]
        if isinstance(sample, dict) and sample.get("utcOffset") is not None:
            return sample["utcOffset"]
    return None


def _parse_google_date(obj: Any) -> Optional[datetime]:
    if not isinstance(obj, dict) or "year" not in obj:
        return None
    try:
        return datetime(
            int(obj["year"]),
            int(obj.get("month") or 1),
            int(obj.get("day") or 1),
            tzinfo=timezone.utc,
        )
    except (KeyError, ValueError, TypeError):
        return None


def _format_google_form_factor(form_factor: Any) -> Optional[str]:
    if not isinstance(form_factor, str) or not form_factor.strip():
        return None
    cleaned = form_factor.strip().replace("_", " ").replace("-", " ")
    if cleaned.lower() in ("unknown", "unspecified", "form factor unspecified"):
        return None
    return " ".join(word.capitalize() for word in cleaned.split())


_GENERIC_PACKAGE_SEGMENTS = frozenset(
    "com org net io de eu uk co app apps android google apple mobile wearable wearables health fitness client release prod dev phone watch sec connect".split()
)


def _extract_generic_package_brand(pkg: str) -> Optional[str]:
    parts = [p.strip() for p in pkg.strip().split(".") if p.strip()]
    if len(parts) < 2:
        return None
    for part in parts:
        lower = part.lower()
        if lower in _GENERIC_PACKAGE_SEGMENTS or lower.isdigit():
            continue
        return part[0].upper() + part[1:]
    return None


def _extract_google_app_label(data_source: Mapping[str, Any]) -> Optional[str]:
    app = data_source.get("application")
    if not isinstance(app, dict):
        return None
    display_name = app.get("displayName") or app.get("name")
    if isinstance(display_name, str) and display_name.strip():
        dn = display_name.strip()
        if dn.lower() not in ("google health", "health connect", "android", "unknown"):
            return dn
    pkg = app.get("packageName") or app.get("id")
    if isinstance(pkg, str) and pkg.strip():
        lower = pkg.strip().lower()
        # Google Health Android app kept the legacy Fitbit package ID after rebranding
        if lower in ("com.fitbit.fitbitmobile", "com.android.healthconnect.controller"):
            return None
        for token, label in (
            ("garmin", "Garmin"),
            ("ouraring", "Oura"),
            (".oura", "Oura"),
            ("fitbit", "Fitbit"),
            ("withings", "Withings"),
            ("polar", "Polar"),
            ("whoop", "Whoop"),
            ("samsung", "Samsung Health"),
            ("shealth", "Samsung Health"),
            ("strava", "Strava"),
            ("suunto", "Suunto"),
            ("coros", "Coros"),
            ("huawei", "Huawei Health"),
            ("xiaomi", "Xiaomi / Zepp"),
            ("zepp", "Xiaomi / Zepp"),
            ("apps.fitness", "Google Fit"),
        ):
            if token in lower:
                return label
        return _extract_generic_package_brand(pkg)
    return None


def _extract_google_device_model(data_source: Any) -> Optional[str]:
    if not isinstance(data_source, dict):
        return None
    app_label = _extract_google_app_label(data_source)
    device = data_source.get("device")
    if isinstance(device, dict):
        display_name = device.get("displayName")
        if isinstance(display_name, str) and display_name.strip():
            return display_name.strip()
        manufacturer = device.get("manufacturer")
        manuf_clean = (
            manufacturer.strip()
            if isinstance(manufacturer, str)
            and manufacturer.strip()
            and manufacturer.strip().lower() != "unknown"
            else None
        )
        model = device.get("model")
        model_clean = (
            model.strip()
            if isinstance(model, str)
            and model.strip()
            and model.strip().lower() not in ("unknown", "unspecified")
            else None
        )
        if model_clean:
            if manuf_clean and manuf_clean.lower() not in model_clean.lower():
                return f"{manuf_clean} {model_clean}"
            return model_clean
        form_factor = _format_google_form_factor(device.get("formFactor"))
        if manuf_clean and form_factor:
            return f"{manuf_clean} {form_factor}"
        if manuf_clean:
            return manuf_clean
        if app_label and form_factor:
            # Avoid combining third-party fitness app brands with Phone (e.g. "Garmin Phone")
            if form_factor.lower() == "phone" or form_factor.lower() in app_label.lower():
                return app_label
            return f"{app_label} {form_factor}"
        if app_label:
            return app_label
        if form_factor:
            return form_factor
    return app_label


class GoogleHealthProvider(BaseCloudProvider):
    """Google Health API v4 provider (Fitbit, Pixel Watch, Health Connect etc.) with Google OAuth 2.0 PKCE.

    Reads metrics via /v4/users/me/dataTypes/{data_type}/dataPoints(:reconcile):
    - Steps, distance, active energy burned
    - Heart rate, resting heart rate, HRV (RMSSD)
    - Oxygen saturation (sample & daily) and daily respiratory rate
    - Sleep intervals & sleep stages (Deep, Light, REM, Awake)
    - Exercise sessions / workouts
    """

    @property
    def provider_name(self) -> str:
        return "google_health"

    def __init__(self, base_url: Optional[str] = None):
        self._settings = get_settings()
        self.base_url = (base_url or self._settings.google_health_api_base_url).rstrip("/")
        self.auth_url = self._settings.google_health_auth_url
        self.token_url = self._settings.google_health_token_url

    def _get_client_credentials(self) -> tuple[str, str]:
        settings = get_settings()
        client_id = settings.google_health_client_id.strip()
        client_secret = settings.google_health_client_secret.strip()
        if not client_id or not client_secret:
            raise ValueError(
                "GOOGLE_HEALTH_CLIENT_ID and GOOGLE_HEALTH_CLIENT_SECRET must be set in the environment"
            )
        return client_id, client_secret

    def generate_pkce_pair(self) -> tuple[str, str]:
        """Generates a 64-char code_verifier and S256 code_challenge per Google OAuth RFC 7636"""
        code_verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return code_verifier, code_challenge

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
            "scope": " ".join(GOOGLE_HEALTH_SCOPES),
            "state": state,
            "redirect_uri": effective_redirect,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent",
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

        data: Dict[str, str] = {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": effective_redirect,
        }
        if code_verifier:
            data["code_verifier"] = code_verifier

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(self.token_url, data=data)
            if resp.status_code != 200:
                logger.error("Google Health token exchange failed: HTTP %s - %s", resp.status_code, resp.text)
                raise ValueError(f"Google Health token exchange failed (HTTP {resp.status_code}): {resp.text}")
            return resp.json()

    async def refresh_access_token(self, refresh_token: str) -> Dict[str, Any]:
        client_id, client_secret = self._get_client_credentials()
        data = {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(self.token_url, data=data)
            if resp.status_code != 200:
                logger.error("Google Health token refresh failed: HTTP %s - %s", resp.status_code, resp.text)
                raise ValueError(f"Google Health token refresh failed (HTTP {resp.status_code}): {resp.text}")
            return resp.json()

    async def fetch_user_info(self, access_token: str) -> Dict[str, Any]:
        """Resolve Google Health healthUserId and fall back to OIDC userinfo sub/email."""
        headers = {"Authorization": f"Bearer {access_token}"}
        health_user_id: Optional[str] = None
        email = ""

        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                id_resp = await client.get(f"{self.base_url}/v4/users/me/identity", headers=headers)
                if id_resp.status_code == 200:
                    raw_id = id_resp.json().get("healthUserId")
                    if raw_id:
                        health_user_id = str(raw_id)
            except Exception as e:
                logger.warning("Failed to fetch Google Health identity: %s", e)

            try:
                info_resp = await client.get("https://www.googleapis.com/oauth2/v3/userinfo", headers=headers)
                if info_resp.status_code == 200:
                    info = info_resp.json()
                    email = info.get("email", "") or ""
                    if not health_user_id and info.get("sub"):
                        health_user_id = str(info["sub"])
            except Exception as e:
                logger.warning("Failed to fetch Google userinfo: %s", e)

        return {
            "userId": health_user_id,
            "email": email,
            "permissions": list(GOOGLE_HEALTH_SCOPES[2:]),
        }

    async def deregister_user(self, access_token: str) -> bool:
        """Revokes the user's Google OAuth 2.0 token."""
        url = "https://oauth2.googleapis.com/revoke"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, data={"token": access_token})
                return resp.status_code == 200
        except Exception as e:
            logger.warning("Failed to revoke Google Health token: %s", e)
            return False

    async def validate_credentials(self, credentials: Dict[str, Any]) -> bool:
        token = credentials.get("token") or credentials.get("access_token")
        return isinstance(token, str) and len(token.strip()) > 0

    async def _fetch_data_points(
        self,
        client: httpx.AsyncClient,
        headers: Dict[str, str],
        data_type: str,
        time_filter: str,
        *,
        use_reconcile: bool = False,
        page_size: int = 100,
    ) -> List[Dict[str, Any]]:
        suffix = "dataPoints:reconcile" if use_reconcile else "dataPoints"
        url = f"{self.base_url}/v4/users/me/dataTypes/{data_type}/{suffix}"
        points: List[Dict[str, Any]] = []
        page_token: Optional[str] = None
        seen_tokens: set[str] = set()

        while True:
            params: Dict[str, Any] = {"pageSize": page_size, "filter": time_filter}
            if page_token:
                params["pageToken"] = page_token
            resp = await client.get(url, headers=headers, params=params)
            if resp.status_code == 401:
                resp.raise_for_status()
            if resp.status_code != 200:
                logger.warning(
                    "Google Health %s (%s) returned HTTP %s: %s",
                    data_type,
                    suffix,
                    resp.status_code,
                    resp.text[:300],
                )
                break
            body = resp.json()
            if not isinstance(body, dict):
                break
            page_points = body.get("dataPoints")
            if isinstance(page_points, list):
                points.extend(p for p in page_points if isinstance(p, dict))
            next_token = body.get("nextPageToken")
            if not isinstance(next_token, str) or not next_token or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            page_token = next_token

        return points

    async def fetch_telemetry(
        self,
        patient_id: str,
        credentials: Dict[str, Any],
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        data_types: Optional[List[str]] = None,
    ) -> IngestPayload:
        now = datetime.now(timezone.utc)
        start = start_time or (now - timedelta(days=1))
        end = end_time or now
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)

        token = credentials.get("token") or credentials.get("access_token", "")
        mock_data = credentials.get("mock_data")

        instantaneous_list: List[InstantaneousMeasurement] = []
        cumulative_list: List[CumulativeMeasurement] = []
        duration_list: List[DurationMeasurement] = []
        waveform_list: List[WaveformMeasurement] = []

        if mock_data:
            inst, cum, dur = self._parse_google_health_bundle(mock_data)
            instantaneous_list.extend(inst)
            cumulative_list.extend(cum)
            duration_list.extend(dur)
        else:
            settings = get_settings()
            use_reconcile = settings.google_health_use_reconcile
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            low_iso, high_iso = _to_rfc3339(start), _to_rfc3339(end)
            low_date = (start.date() - timedelta(days=1)).isoformat()
            high_date = (end.date() + timedelta(days=1)).isoformat()

            async with httpx.AsyncClient(timeout=20.0) as client:
                fetch_jobs = [
                    (
                        "steps",
                        f'steps.interval.start_time >= "{low_iso}" AND steps.interval.start_time < "{high_iso}"',
                        use_reconcile,
                        100,
                        self._parse_steps_points,
                    ),
                    (
                        "distance",
                        f'distance.interval.start_time >= "{low_iso}" AND distance.interval.start_time < "{high_iso}"',
                        use_reconcile,
                        100,
                        self._parse_distance_points,
                    ),
                    (
                        "active-energy-burned",
                        f'active_energy_burned.interval.start_time >= "{low_iso}" AND active_energy_burned.interval.start_time < "{high_iso}"',
                        use_reconcile,
                        100,
                        self._parse_active_energy_points,
                    ),
                    (
                        "heart-rate",
                        f'heart_rate.sample_time.physical_time >= "{low_iso}" AND heart_rate.sample_time.physical_time < "{high_iso}"',
                        use_reconcile,
                        100,
                        self._parse_heart_rate_points,
                    ),
                    (
                        "daily-resting-heart-rate",
                        f'daily_resting_heart_rate.date >= "{low_date}" AND daily_resting_heart_rate.date < "{high_date}"',
                        False,
                        100,
                        self._parse_daily_resting_hr_points,
                    ),
                    (
                        "heart-rate-variability",
                        f'heart_rate_variability.sample_time.physical_time >= "{low_iso}" AND heart_rate_variability.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_hrv_points,
                    ),
                    (
                        "oxygen-saturation",
                        f'oxygen_saturation.sample_time.physical_time >= "{low_iso}" AND oxygen_saturation.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_spo2_points,
                    ),
                    (
                        "daily-oxygen-saturation",
                        f'daily_oxygen_saturation.date >= "{low_date}" AND daily_oxygen_saturation.date < "{high_date}"',
                        False,
                        100,
                        self._parse_daily_spo2_points,
                    ),
                    (
                        "daily-respiratory-rate",
                        f'daily_respiratory_rate.date >= "{low_date}" AND daily_respiratory_rate.date < "{high_date}"',
                        False,
                        100,
                        self._parse_daily_respiratory_points,
                    ),
                    (
                        "sleep",
                        f'sleep.interval.end_time >= "{low_iso}" AND sleep.interval.end_time < "{high_iso}"',
                        False,
                        25,
                        self._parse_sleep_points,
                    ),
                    (
                        "floors",
                        f'floors.interval.start_time >= "{low_iso}" AND floors.interval.start_time < "{high_iso}"',
                        use_reconcile,
                        100,
                        self._parse_floors_points,
                    ),
                    (
                        "weight",
                        f'weight.sample_time.physical_time >= "{low_iso}" AND weight.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_weight_points,
                    ),
                    (
                        "body-fat",
                        f'body_fat.sample_time.physical_time >= "{low_iso}" AND body_fat.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_body_fat_points,
                    ),
                    (
                        "vo2-max",
                        f'vo2_max.sample_time.physical_time >= "{low_iso}" AND vo2_max.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_vo2_max_points,
                    ),
                    (
                        "run-vo2-max",
                        f'run_vo2_max.sample_time.physical_time >= "{low_iso}" AND run_vo2_max.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_run_vo2_max_points,
                    ),
                    (
                        "blood-glucose",
                        f'blood_glucose.sample_time.physical_time >= "{low_iso}" AND blood_glucose.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_blood_glucose_points,
                    ),
                    (
                        "core-body-temperature",
                        f'core_body_temperature.sample_time.physical_time >= "{low_iso}" AND core_body_temperature.sample_time.physical_time < "{high_iso}"',
                        False,
                        100,
                        self._parse_body_temperature_points,
                    ),
                    (
                        "exercise",
                        f'exercise.interval.civil_start_time >= "{low_date}" AND exercise.interval.civil_start_time < "{high_date}"',
                        False,
                        25,
                        lambda pts: self._parse_exercise_points(pts, start, end),
                    ),
                ]

                allowed_types = {dt.strip().lower() for dt in data_types if isinstance(dt, str) and dt.strip()} if data_types else None

                for data_type, time_filter, reconcile, page_size, parser in fetch_jobs:
                    if allowed_types is not None and data_type not in allowed_types:
                        continue
                    try:
                        pts = await self._fetch_data_points(
                            client,
                            headers,
                            data_type,
                            time_filter,
                            use_reconcile=reconcile,
                            page_size=page_size,
                        )
                        if not pts:
                            continue
                        inst, cum, dur = parser(pts)
                        instantaneous_list.extend(inst)
                        cumulative_list.extend(cum)
                        duration_list.extend(dur)
                    except httpx.HTTPStatusError as e:
                        if e.response is not None and e.response.status_code == 401:
                            raise
                        logger.warning("Failed to fetch Google Health %s: %s", data_type, e)
                    except Exception as e:
                        logger.warning("Failed to fetch Google Health %s: %s", data_type, e)

        return IngestPayload(
            deviceInfo=DeviceInfo(
                platform="GoogleHealth",
                deviceId="cloud-connector:google-health",
                authorizationToken="cloud-connector-google-health",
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
            sourceName="Google Health API",
            sourcePlatform="google-health",
            sourceId="google-health-cloud",
            participantId=patient_id,
            timestamp=now,
        )

    def _parse_google_health_bundle(
        self, bundle: Dict[str, Any]
    ) -> tuple[List[InstantaneousMeasurement], List[CumulativeMeasurement], List[DurationMeasurement]]:
        inst: List[InstantaneousMeasurement] = []
        cum: List[CumulativeMeasurement] = []
        dur: List[DurationMeasurement] = []

        parsers = (
            ("steps", self._parse_steps_points),
            ("distance", self._parse_distance_points),
            ("active_energy", self._parse_active_energy_points),
            ("heart_rate", self._parse_heart_rate_points),
            ("daily_resting_heart_rate", self._parse_daily_resting_hr_points),
            ("heart_rate_variability", self._parse_hrv_points),
            ("oxygen_saturation", self._parse_spo2_points),
            ("daily_oxygen_saturation", self._parse_daily_spo2_points),
            ("daily_respiratory_rate", self._parse_daily_respiratory_points),
            ("floors", self._parse_floors_points),
            ("weight", self._parse_weight_points),
            ("body_fat", self._parse_body_fat_points),
            ("vo2_max", self._parse_vo2_max_points),
            ("run_vo2_max", self._parse_run_vo2_max_points),
            ("blood_glucose", self._parse_blood_glucose_points),
            ("core_body_temperature", self._parse_body_temperature_points),
            ("sleep", self._parse_sleep_points),
            ("exercise", self._parse_exercise_points),
        )
        for key, parser in parsers:
            raw = bundle.get(key)
            if not raw:
                continue
            points = raw.get("dataPoints", []) if isinstance(raw, dict) else raw
            if not isinstance(points, list):
                continue
            p_inst, p_cum, p_dur = parser(points)
            inst.extend(p_inst)
            cum.extend(p_cum)
            dur.extend(p_dur)

        attach_source_device_id((inst, cum, dur), extract_device_model(bundle))
        return inst, cum, dur

    @staticmethod
    def _point_meta(point: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> tuple[Dict[str, Any], Optional[str]]:
        device_model = _extract_google_device_model(point.get("dataSource"))
        meta: Dict[str, Any] = {"provider": "google_health", "source": "google_health_api"}
        if device_model:
            meta["device_model"] = device_model
        if point.get("name"):
            meta["external_id"] = point["name"]
        if extra:
            meta.update(extra)
        return meta, device_model

    def _parse_steps_points(self, points: List[Dict[str, Any]]):
        cum: List[CumulativeMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, cum):
            steps = pt.get("steps") or {}
            interval = steps.get("interval") or {}
            start_dt, end_dt = _parse_rfc3339(interval.get("startTime")), _parse_rfc3339(interval.get("endTime"))
            count = _parse_number(steps.get("count"))
            if start_dt and end_dt and count is not None:
                meta, dev = self._point_meta(pt)
                cum.append(
                    CumulativeMeasurement(
                        type="STEPS",
                        value=count,
                        unit="count",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return [], cum, []

    def _parse_distance_points(self, points: List[Dict[str, Any]]):
        cum: List[CumulativeMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, cum):
            dist = pt.get("distance") or {}
            interval = dist.get("interval") or {}
            start_dt, end_dt = _parse_rfc3339(interval.get("startTime")), _parse_rfc3339(interval.get("endTime"))
            mm = _parse_number(dist.get("millimeters"))
            if start_dt and end_dt and mm is not None:
                meta, dev = self._point_meta(pt)
                cum.append(
                    CumulativeMeasurement(
                        type="DISTANCE_WALKING_RUNNING",
                        value=round(mm * 0.001, 3),
                        unit="m",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return [], cum, []

    def _parse_active_energy_points(self, points: List[Dict[str, Any]]):
        cum: List[CumulativeMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, cum):
            energy = pt.get("activeEnergyBurned") or {}
            interval = energy.get("interval") or {}
            start_dt, end_dt = _parse_rfc3339(interval.get("startTime")), _parse_rfc3339(interval.get("endTime"))
            kcal = _parse_number(energy.get("kcal"))
            if start_dt and end_dt and kcal is not None:
                meta, dev = self._point_meta(pt)
                cum.append(
                    CumulativeMeasurement(
                        type="ACTIVE_ENERGY_BURNED",
                        value=kcal,
                        unit="kcal",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return [], cum, []

    def _parse_heart_rate_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            hr = pt.get("heartRate") or {}
            ts = _parse_rfc3339((hr.get("sampleTime") or {}).get("physicalTime"))
            bpm = _parse_number(hr.get("beatsPerMinute"))
            if ts and bpm is not None:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="HEART_RATE",
                        timestamp=ts,
                        value=bpm,
                        unit="count/min",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_daily_resting_hr_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            rhr = pt.get("dailyRestingHeartRate") or {}
            ts = _parse_google_date(rhr.get("date"))
            bpm = _parse_number(rhr.get("beatsPerMinute"))
            if ts and bpm is not None:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="RESTING_HEART_RATE",
                        timestamp=ts,
                        value=bpm,
                        unit="count/min",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_hrv_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            hrv = pt.get("heartRateVariability") or {}
            ts = _parse_rfc3339((hrv.get("sampleTime") or {}).get("physicalTime"))
            rmssd = _parse_number(hrv.get("rootMeanSquareOfSuccessiveDifferencesMilliseconds"))
            if ts and rmssd is not None:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="HEART_RATE_VARIABILITY",
                        timestamp=ts,
                        value=rmssd,
                        unit="ms",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_spo2_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            spo2 = pt.get("oxygenSaturation") or {}
            ts = _parse_rfc3339((spo2.get("sampleTime") or {}).get("physicalTime"))
            pct = _parse_number(spo2.get("percentage"))
            if ts and pct is not None:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="OXYGEN_SATURATION",
                        timestamp=ts,
                        value=pct,
                        unit="%",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_daily_spo2_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            spo2 = pt.get("dailyOxygenSaturation") or {}
            ts = _parse_google_date(spo2.get("date"))
            pct = _parse_number(spo2.get("averagePercentage"))
            if ts and pct is not None:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="OXYGEN_SATURATION",
                        timestamp=ts,
                        value=pct,
                        unit="%",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_daily_respiratory_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            resp = pt.get("dailyRespiratoryRate") or {}
            ts = _parse_google_date(resp.get("date"))
            brpm = _parse_number(resp.get("breathsPerMinute"))
            if ts and brpm is not None:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="RESPIRATORY_RATE",
                        timestamp=ts,
                        value=brpm,
                        unit="breaths/min",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_floors_points(self, points: List[Dict[str, Any]]):
        cum: List[CumulativeMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, cum):
            fl = pt.get("floors") or {}
            interval = fl.get("interval") or {}
            start_dt, end_dt = _parse_rfc3339(interval.get("startTime")), _parse_rfc3339(interval.get("endTime"))
            count = _parse_number(fl.get("count"))
            if start_dt and end_dt and count is not None:
                meta, dev = self._point_meta(pt)
                cum.append(
                    CumulativeMeasurement(
                        type="FLIGHTS_CLIMBED",
                        value=count,
                        unit="count",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return [], cum, []

    def _parse_weight_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            wt = pt.get("weight") or {}
            ts = _parse_rfc3339((wt.get("sampleTime") or {}).get("physicalTime"))
            grams = _parse_number(wt.get("weightGrams"))
            if ts and grams is not None and grams > 0:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="WEIGHT",
                        timestamp=ts,
                        value=round(grams / 1000.0, 3),
                        unit="kg",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_body_fat_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            bf = pt.get("bodyFat") or {}
            ts = _parse_rfc3339((bf.get("sampleTime") or {}).get("physicalTime"))
            pct = _parse_number(bf.get("percentage"))
            if ts and pct is not None and pct >= 0:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="BODY_FAT_PERCENTAGE",
                        timestamp=ts,
                        value=pct,
                        unit="%",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_vo2_max_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            v = pt.get("vo2Max") or {}
            ts = _parse_rfc3339((v.get("sampleTime") or {}).get("physicalTime"))
            val = _parse_number(v.get("vo2Max"))
            if ts and val is not None and val > 0:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="VO2_MAX",
                        timestamp=ts,
                        value=val,
                        unit="mL/kg/min",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_run_vo2_max_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            v = pt.get("runVo2Max") or {}
            ts = _parse_rfc3339((v.get("sampleTime") or {}).get("physicalTime"))
            val = _parse_number(v.get("runVo2Max"))
            if ts and val is not None and val > 0:
                meta, dev = self._point_meta(pt, {"metric": "run_vo2_max"})
                inst.append(
                    InstantaneousMeasurement(
                        type="VO2_MAX",
                        timestamp=ts,
                        value=val,
                        unit="mL/kg/min",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_blood_glucose_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            bg = pt.get("bloodGlucose") or {}
            ts = _parse_rfc3339((bg.get("sampleTime") or {}).get("physicalTime"))
            val = _parse_number(bg.get("bloodGlucoseMilligramsPerDeciliter"))
            if ts and val is not None and val > 0:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="BLOOD_GLUCOSE",
                        timestamp=ts,
                        value=val,
                        unit="mg/dL",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_body_temperature_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        for pt in keep_local_offset(points, _local_offset, inst):
            bt = pt.get("coreBodyTemperature") or {}
            ts = _parse_rfc3339((bt.get("sampleTime") or {}).get("physicalTime"))
            val = _parse_number(bt.get("temperatureCelsius"))
            if ts and val is not None:
                meta, dev = self._point_meta(pt)
                inst.append(
                    InstantaneousMeasurement(
                        type="BODY_TEMPERATURE",
                        timestamp=ts,
                        value=val,
                        unit="Cel",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )
        return inst, [], []

    def _parse_sleep_points(self, points: List[Dict[str, Any]]):
        inst: List[InstantaneousMeasurement] = []
        dur: List[DurationMeasurement] = []

        for pt in keep_local_offset(points, _local_offset, inst, dur):
            sleep = pt.get("sleep") or {}
            interval = sleep.get("interval") or {}
            start_dt, end_dt = _parse_rfc3339(interval.get("startTime")), _parse_rfc3339(interval.get("endTime"))
            if not (start_dt and end_dt and end_dt > start_dt):
                continue

            meta, dev = self._point_meta(pt)
            summary = sleep.get("summary") or {}
            asleep_min = _parse_number(summary.get("minutesAsleep"))
            total_min = asleep_min if asleep_min is not None else (end_dt - start_dt).total_seconds() / 60.0

            dur.append(
                DurationMeasurement(
                    type="SLEEP",
                    value=round(total_min, 6),
                    unit="MINUTE",
                    startTime=start_dt,
                    endTime=end_dt,
                    durationMinutes=round(total_min, 6),
                    sourceDeviceId=dev,
                    metadata=meta,
                )
            )

            score = _parse_number((sleep.get("metadata") or {}).get("efficiency") or sleep.get("sleepScore"))
            if score is not None:
                inst.append(
                    InstantaneousMeasurement(
                        type="SLEEP_SCORE",
                        timestamp=end_dt,
                        value=score,
                        unit="SCORE",
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )

            for stage in keep_local_offset(sleep.get("stages") or [], lambda s: s.get("startUtcOffset"), dur):
                if not isinstance(stage, dict):
                    continue
                stage_type = SLEEP_STAGE_MAP.get(str(stage.get("type", "")).upper())
                s_start = _parse_rfc3339(stage.get("startTime"))
                s_end = _parse_rfc3339(stage.get("endTime"))
                if stage_type and s_start and s_end and s_end > s_start:
                    mins = round((s_end - s_start).total_seconds() / 60.0, 6)
                    dur.append(
                        DurationMeasurement(
                            type=stage_type,
                            value=mins,
                            unit="MINUTE",
                            startTime=s_start,
                            endTime=s_end,
                            durationMinutes=mins,
                            sourceDeviceId=dev,
                            metadata=meta,
                        )
                    )

        return inst, [], dur

    def _parse_exercise_points(
        self,
        points: List[Dict[str, Any]],
        window_start: Optional[datetime] = None,
        window_end: Optional[datetime] = None,
    ):
        inst: List[InstantaneousMeasurement] = []
        cum: List[CumulativeMeasurement] = []
        dur: List[DurationMeasurement] = []

        for pt in keep_local_offset(points, _local_offset, inst, cum, dur):
            ex = pt.get("exercise") or {}
            interval = ex.get("interval") or {}
            start_dt, end_dt = _parse_rfc3339(interval.get("startTime")), _parse_rfc3339(interval.get("endTime"))
            if not (start_dt and end_dt and end_dt > start_dt):
                continue
            if window_start and start_dt < window_start:
                continue
            if window_end and start_dt >= window_end:
                continue

            sport = str(ex.get("exerciseType") or "WORKOUT").upper()
            meta, dev = self._point_meta(pt, {"sport": sport})
            mins = round((end_dt - start_dt).total_seconds() / 60.0, 6)
            dur.append(
                DurationMeasurement(
                    type="EXERCISE_TIME",
                    value=mins,
                    unit="MINUTE",
                    startTime=start_dt,
                    endTime=end_dt,
                    durationMinutes=mins,
                    sourceDeviceId=dev,
                    metadata=meta,
                )
            )

            metrics = ex.get("metricsSummary") or {}
            kcal = _parse_number(metrics.get("caloriesKcal"))
            if kcal is not None and kcal > 0:
                cum.append(
                    CumulativeMeasurement(
                        type="ACTIVE_ENERGY_BURNED",
                        value=kcal,
                        unit="kcal",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )

            dist_mm = _parse_number(metrics.get("distanceMillimeters"))
            if dist_mm is not None and dist_mm > 0:
                cum.append(
                    CumulativeMeasurement(
                        type="DISTANCE_WALKING_RUNNING",
                        value=round(dist_mm * 0.001, 3),
                        unit="m",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        sourceDeviceId=dev,
                        metadata=meta,
                    )
                )

            avg_hr = _parse_number(metrics.get("averageHeartRateBeatsPerMinute"))
            if avg_hr is not None and avg_hr > 0:
                inst.append(
                    InstantaneousMeasurement(
                        type="HEART_RATE",
                        timestamp=end_dt,
                        value=avg_hr,
                        unit="count/min",
                        sourceDeviceId=dev,
                        metadata={**meta, "metric": "average_heart_rate"},
                    )
                )

        return inst, cum, dur

    def verify_webhook_headers(self, headers: Mapping[str, str]) -> None:
        expected = get_settings().google_health_webhook_secret.strip()
        if not expected:
            raise PermissionError("GOOGLE_HEALTH_WEBHOOK_SECRET is not configured")
        provided = headers.get("authorization") or headers.get("Authorization") or ""
        scheme, _, token = provided.strip().partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(token.strip(), expected):
            raise PermissionError("Invalid Google Health webhook Authorization header")

    def handle_webhook_handshake(
        self,
        data: Any,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
    ) -> Optional[Dict[str, Any]]:
        if isinstance(data, dict) and data.get("type") == "verification":
            logger.info("Google Health webhook endpoint verified")
            return {"status": "verified"}
        return None

    def extract_webhook_pull_targets(self, data: Any) -> List[WebhookPullTarget]:
        """Extracts notify-only REST pull targets from Google Health webhook notification batches."""
        items = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        grouped: Dict[str, Dict[str, Any]] = {}

        for item in items:
            if not isinstance(item, dict):
                continue
            payload_data = item.get("data")
            if not isinstance(payload_data, dict):
                continue
            if str(payload_data.get("operation") or "UPSERT").upper() == "DELETE":
                continue

            uid = payload_data.get("healthUserId")
            if uid is None or not str(uid).strip():
                continue
            uid_str = str(uid).strip()

            entry = grouped.setdefault(
                uid_str,
                {"starts": [], "ends": [], "data_types": []},
            )
            data_type = payload_data.get("dataType")
            if isinstance(data_type, str) and data_type.strip():
                dt_norm = data_type.strip().lower()
                if dt_norm not in entry["data_types"]:
                    entry["data_types"].append(dt_norm)

            for interval in payload_data.get("intervals") or []:
                if not isinstance(interval, dict):
                    continue
                physical = interval.get("physicalTimeInterval")
                if not isinstance(physical, dict):
                    continue
                start_dt = _parse_rfc3339(physical.get("startTime"))
                end_dt = _parse_rfc3339(physical.get("endTime"))
                if start_dt:
                    entry["starts"].append(start_dt)
                if end_dt:
                    entry["ends"].append(end_dt)

        targets: List[WebhookPullTarget] = []
        for uid_str, entry in grouped.items():
            starts = entry["starts"]
            ends = entry["ends"]
            if starts and ends:
                start_bound = min(starts)
                end_bound = max(ends) + timedelta(seconds=1)
            elif starts:
                start_bound = min(starts)
                end_bound = start_bound + timedelta(hours=1)
            else:
                start_bound = None
                end_bound = None
            targets.append(
                WebhookPullTarget(
                    provider_user_id=uid_str,
                    start_time=start_bound,
                    end_time=end_bound,
                    data_types=entry["data_types"] or None,
                    operation="UPSERT",
                )
            )
        return targets

    async def fetch_webhook_telemetry(
        self,
        *,
        patient_id: str,
        credentials: Dict[str, Any],
        target: WebhookPullTarget,
    ) -> IngestPayload:
        return await self.fetch_telemetry(
            patient_id=patient_id,
            credentials=credentials,
            start_time=target.start_time,
            end_time=target.end_time,
            data_types=target.data_types,
        )

    def parse_webhook_payload(
        self,
        data: Any,
        resolve_patient_id: Callable[[str], Optional[str]],
        default_patient_id: Optional[str] = None,
    ) -> List[IngestPayload]:
        logger.info("Received Google Health API webhook notification: %s", data)
        return []
