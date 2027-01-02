import base64
from bisect import bisect_left, bisect_right
import hashlib
import hmac
import logging
import re
import secrets
from statistics import median
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional, List, Callable, Mapping
from urllib.parse import urlencode
import httpx

from .base import BaseCloudProvider, WebhookPullTarget, attach_source_device_id, extract_device_model
from ..models import (
    IngestPayload,
    DeviceInfo,
    BatchInfo,
    Measurements,
    InstantaneousMeasurement,
    CumulativeMeasurement,
    DurationMeasurement,
    WaveformMeasurement,
)
from ..config import get_settings

logger = logging.getLogger(__name__)


class OuraProvider(BaseCloudProvider):
    """Oura Ring Cloud Provider
    Supports Oura OAuth 2.0 PKCE user authorization, token refresh and telemetry sync:
    - Sleep duration & sleep stages (Light, Deep, REM, Awake) + Sleep Score
    - Daily Readiness Score & Resting Heart Rate (HRV balance, body temp)
    - Continuous Heart Rate (5-minute bzw. live resolution)
    - Workouts (Active Calories, Distance, Duration)
    - Daily Blood Oxygen (SpO2)
    """

    @property
    def provider_name(self) -> str:
        return "oura"

    def __init__(self, base_url: Optional[str] = None):
        self._settings = get_settings()
        self.base_url = base_url or self._settings.oura_api_base_url
        self.auth_url = self._settings.oura_auth_url
        self.token_url = self._settings.oura_token_url

    def _get_client_credentials(self) -> tuple[str, str]:
        settings = get_settings()
        client_id = settings.oura_client_id.strip()
        client_secret = settings.oura_client_secret.strip()
        if not client_id or not client_secret:
            raise ValueError(
                "OURA_CLIENT_ID and OURA_CLIENT_SECRET must be set in the environment"
            )
        return client_id, client_secret

    def _build_basic_auth_header(self, client_id: str, client_secret: str) -> str:
        raw = f"{client_id}:{client_secret}".encode("utf-8")
        return f"Basic {base64.b64encode(raw).decode('ascii')}"

    def generate_pkce_pair(self) -> tuple[str, str]:
        """Generates a 64-char code_verifier and S256 code_challenge per RFC 7636."""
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
        scopes = ["daily", "heart_health", "heartrate", "personal", "ring_configuration", "session", "sleep", "spo2", "workout", "email"]
        params = {
            "client_id": client_id,
            "response_type": "code",
            "scope": " ".join(scopes),
            "state": state,
            "redirect_uri": effective_redirect,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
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
        }
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": code_verifier,
            "redirect_uri": effective_redirect,
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(self.token_url, data=data, headers=headers)
            if resp.status_code != 200:
                logger.error("Oura token exchange failed: HTTP %s - %s", resp.status_code, resp.text)
                raise ValueError(f"Oura token exchange failed (HTTP {resp.status_code}): {resp.text}")
            return resp.json()

    async def refresh_access_token(self, refresh_token: str) -> Dict[str, Any]:
        client_id, client_secret = self._get_client_credentials()
        headers = {
            "Authorization": self._build_basic_auth_header(client_id, client_secret),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(self.token_url, data=data, headers=headers)
            if resp.status_code != 200:
                logger.error("Oura token refresh failed: HTTP %s - %s", resp.status_code, resp.text)
                raise ValueError(f"Oura token refresh failed (HTTP {resp.status_code}): {resp.text}")
            return resp.json()

    async def fetch_user_info(self, access_token: str) -> Dict[str, Any]:
        url = f"{self.base_url.rstrip('/')}/usercollection/personal_info"
        headers = {"Authorization": f"Bearer {access_token}"}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    user_id = data.get("id") or "oura-user"
                    return {
                        "userId": str(user_id),
                        "email": data.get("email", ""),
                        "permissions": ["daily", "heartrate", "personal", "session", "sleep", "workout"],
                    }
        except Exception as e:
            logger.warning("Failed to fetch Oura personal_info: %s", e)

        return {"userId": "oura-user", "permissions": ["daily", "heartrate", "sleep"]}

    async def deregister_user(self, access_token: str) -> bool:
        url = "https://api.ouraring.com/oauth/revoke"
        data = {"token": access_token}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, data=data)
                return resp.status_code == 200
        except Exception as e:
            logger.warning("Failed to revoke Oura token: %s", e)
            return False

    async def validate_credentials(self, credentials: Dict[str, Any]) -> bool:
        token = credentials.get("token") or credentials.get("access_token") or credentials.get("personal_token")
        if not token or not isinstance(token, str):
            return False
        return len(token.strip()) > 0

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

        token = credentials.get("token") or credentials.get("access_token") or credentials.get("personal_token", "")
        mock_data = credentials.get("mock_data")

        instantaneous_list: List[InstantaneousMeasurement] = []
        cumulative_list: List[CumulativeMeasurement] = []
        duration_list: List[DurationMeasurement] = []
        waveform_list: List[WaveformMeasurement] = []

        if mock_data:
            inst, cum, dur = self._parse_oura_bundle(mock_data)
            instantaneous_list.extend(inst)
            cumulative_list.extend(cum)
            duration_list.extend(dur)
        else:
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            # Oura API v2 end_date is exclusive; only add +1d to end_date (plus timezone margin near midnight)
            start_date_str = (start - timedelta(hours=12)).date().isoformat()
            end_date_str = ((end + timedelta(hours=14)).date() + timedelta(days=1)).isoformat()
            start_dt_str = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            end_dt_str = end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            wanted = {dt.strip().lower() for dt in (data_types or []) if dt and dt.strip()}

            def _should_fetch(*names: str) -> bool:
                return not wanted or bool(wanted.intersection(names))

            async with httpx.AsyncClient(timeout=15.0) as client:
                # Track whether the access token already succeeded on any endpoint in this sync
                any_endpoint_succeeded = False

                # Sleep data (sleep periods & stages)
                if _should_fetch("sleep", "daily_sleep"):
                    try:
                        sleep_data = await self._fetch_paginated(
                            client,
                            f"{self.base_url.rstrip('/')}/usercollection/sleep",
                            {"start_date": start_date_str, "end_date": end_date_str},
                            headers,
                        )
                        if sleep_data is not None:
                            any_endpoint_succeeded = True
                            inst, dur = self._parse_sleep(sleep_data)
                            instantaneous_list.extend(inst)
                            duration_list.extend(dur)
                    except httpx.HTTPStatusError as e:
                        status = e.response.status_code if e.response is not None else None
                        if status == 429 or (status == 401 and not any_endpoint_succeeded):
                            raise
                        logger.warning("Failed to fetch Oura sleep: %s", e)
                    except Exception as e:
                        logger.warning("Failed to fetch Oura sleep: %s", e)

                # Daily Readiness & Daily Sleep score
                if _should_fetch("daily_readiness", "sleep", "daily_sleep"):
                    try:
                        readiness_data = await self._fetch_paginated(
                            client,
                            f"{self.base_url.rstrip('/')}/usercollection/daily_readiness",
                            {"start_date": start_date_str, "end_date": end_date_str},
                            headers,
                        )
                        if readiness_data is not None:
                            any_endpoint_succeeded = True
                            inst = self._parse_daily_readiness(readiness_data)
                            instantaneous_list.extend(inst)
                    except httpx.HTTPStatusError as e:
                        status = e.response.status_code if e.response is not None else None
                        if status == 429 or (status == 401 and not any_endpoint_succeeded):
                            raise
                        logger.warning("Failed to fetch Oura readiness: %s", e)
                    except Exception as e:
                        logger.warning("Failed to fetch Oura readiness: %s", e)

                # Workouts (fetched before HR for workout intervals)
                workout_windows: List[tuple[float, float]] = []
                if _should_fetch("workout", "session"):
                    try:
                        workout_data = await self._fetch_paginated(
                            client,
                            f"{self.base_url.rstrip('/')}/usercollection/workout",
                            {"start_date": start_date_str, "end_date": end_date_str},
                            headers,
                        )
                        if workout_data is not None:
                            any_endpoint_succeeded = True
                            cum, dur = self._parse_workouts(workout_data)
                            cumulative_list.extend(cum)
                            duration_list.extend(dur)
                            workout_windows = [
                                (d.startTime.timestamp(), d.endTime.timestamp())
                                for d in dur
                                if d.type == "EXERCISE_TIME"
                            ]
                    except httpx.HTTPStatusError as e:
                        status = e.response.status_code if e.response is not None else None
                        if status == 429 or (status == 401 and not any_endpoint_succeeded):
                            raise
                        logger.warning("Failed to fetch Oura workouts: %s", e)
                    except Exception as e:
                        logger.warning("Failed to fetch Oura workouts: %s", e)

                # Continuous Heart Rate (always included on webhook pulls)
                try:
                    hr_data = await self._fetch_paginated(
                        client,
                        f"{self.base_url.rstrip('/')}/usercollection/heartrate",
                        {"start_datetime": start_dt_str, "end_datetime": end_dt_str},
                        headers,
                    )
                    if hr_data is not None:
                        any_endpoint_succeeded = True
                        inst = self._parse_heart_rate(hr_data, workout_windows=workout_windows)
                        instantaneous_list.extend(inst)
                except httpx.HTTPStatusError as e:
                    status = e.response.status_code if e.response is not None else None
                    if status == 429 or (status == 401 and not any_endpoint_succeeded):
                        raise
                    logger.warning("Failed to fetch Oura heart rate: %s", e)
                except Exception as e:
                    logger.warning("Failed to fetch Oura heart rate: %s", e)

                # SpO2
                if _should_fetch("daily_spo2", "sleep"):
                    try:
                        spo2_data = await self._fetch_paginated(
                            client,
                            f"{self.base_url.rstrip('/')}/usercollection/daily_spo2",
                            {"start_date": start_date_str, "end_date": end_date_str},
                            headers,
                        )
                        if spo2_data is not None:
                            any_endpoint_succeeded = True
                            inst = self._parse_spo2(spo2_data)
                            instantaneous_list.extend(inst)
                    except httpx.HTTPStatusError as e:
                        status = e.response.status_code if e.response is not None else None
                        if status == 429 or (status == 401 and not any_endpoint_succeeded):
                            raise
                        logger.info("Skipping Oura SpO2 (HTTP %s, likely missing scope)", status)
                    except Exception as e:
                        logger.warning("Failed to fetch Oura SpO2: %s", e)

                # Daily Activity (Steps)
                if _should_fetch("daily_activity"):
                    try:
                        activity_data = await self._fetch_paginated(
                            client,
                            f"{self.base_url.rstrip('/')}/usercollection/daily_activity",
                            {"start_date": start_date_str, "end_date": end_date_str},
                            headers,
                        )
                        if activity_data is not None:
                            any_endpoint_succeeded = True
                            cumulative_list.extend(self._parse_daily_activity(activity_data))
                    except httpx.HTTPStatusError as e:
                        status = e.response.status_code if e.response is not None else None
                        if status == 429 or (status == 401 and not any_endpoint_succeeded):
                            raise
                        logger.warning("Failed to fetch Oura daily activity: %s", e)
                    except Exception as e:
                        logger.warning("Failed to fetch Oura daily activity: %s", e)

                # VO2 Max
                if _should_fetch("vo2_max", "vO2_max"):
                    try:
                        vo2_data = await self._fetch_paginated(
                            client,
                            f"{self.base_url.rstrip('/')}/usercollection/vO2_max",
                            {"start_date": start_date_str, "end_date": end_date_str},
                            headers,
                        )
                        if vo2_data is not None:
                            any_endpoint_succeeded = True
                            instantaneous_list.extend(self._parse_vo2_max(vo2_data))
                    except httpx.HTTPStatusError as e:
                        status = e.response.status_code if e.response is not None else None
                        if status == 429 or (status == 401 and not any_endpoint_succeeded):
                            raise
                        logger.info("Skipping Oura VO2 max (HTTP %s, likely missing scope)", status)
                    except Exception as e:
                        logger.warning("Failed to fetch Oura VO2 max: %s", e)

                # Ring Configuration
                try:
                    ring_url = f"{self.base_url.rstrip('/')}/usercollection/ring_configuration"
                    ring_resp = await client.get(ring_url, headers=headers)
                    if ring_resp.status_code == 200:
                        ring_model = self._extract_ring_model(ring_resp.json())
                        attach_source_device_id(
                            (instantaneous_list, cumulative_list, duration_list),
                            ring_model,
                        )
                except Exception as e:
                    logger.debug("Failed to fetch Oura ring configuration: %s", e)

        return IngestPayload(
            deviceInfo=DeviceInfo(
                platform="Oura",
                deviceId="cloud-connector:oura",
                authorizationToken="cloud-connector-oura",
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
            sourceName="Oura Cloud API (Oura Ring)",
            sourcePlatform="oura",
            sourceId="oura-cloud",
            participantId=patient_id,
            timestamp=now,
        )

    @staticmethod
    def _extract_ring_model(payload: Any) -> Optional[str]:
        """Formats Oura /usercollection/ring_configuration into a readable model name"""
        items = payload.get("data") if isinstance(payload, dict) else (payload if isinstance(payload, list) else None)
        ring: Optional[Dict[str, Any]] = None
        if isinstance(items, list):
            dicts = [item for item in items if isinstance(item, dict)]
            if dicts:
                dicts.sort(key=lambda d: str(d.get("set_up_at") or ""))
                ring = dicts[-1]
        elif isinstance(payload, dict):
            ring = payload

        if ring:
            hw = ring.get("hardware_type")
            design = ring.get("design")
            hw_label: Optional[str] = None
            hw_num: Optional[str] = None
            if isinstance(hw, str) and hw.strip():
                cleaned_hw = hw.strip()
                m = re.match(r"^(?:gen|or|ring)\s*(\d+)$", cleaned_hw, flags=re.IGNORECASE)
                if m:
                    hw_num = m.group(1)
                    hw_label = f"Gen {hw_num}"
                else:
                    hw_label = cleaned_hw
            design_label: Optional[str] = None
            if isinstance(design, str) and design.strip():
                cleaned_design = design.strip().replace("_", " ").replace("-", " ")
                if cleaned_design.lower() not in ("unknown", "other", "none"):
                    compact_design = cleaned_design.lower().replace(" ", "")
                    redundant = (
                        {f"gen{hw_num}", f"ring{hw_num}", f"or{hw_num}"}
                        if hw_num
                        else set()
                    )
                    if hw_label:
                        redundant.add(hw_label.lower().replace(" ", ""))
                    # Avoid redundant
                    if compact_design not in redundant:
                        design_label = " ".join(w.capitalize() for w in cleaned_design.split())
            parts = [p for p in (hw_label, design_label) if p]
            if parts:
                return " ".join(parts)

        return extract_device_model(payload)

    async def _fetch_paginated(
        self,
        client: httpx.AsyncClient,
        base_endpoint: str,
        params: Dict[str, str],
        headers: Dict[str, str],
        max_pages: int = 50,
    ) -> Optional[Dict[str, Any]]:
        """Follow Oura next_token pagination for large ranges (e.g. >1000 HR points)"""
        items: List[Any] = []
        next_token: Optional[str] = None
        for _ in range(max_pages):
            query = dict(params)
            if next_token:
                query["next_token"] = next_token
            resp = await client.get(f"{base_endpoint}?{urlencode(query)}", headers=headers)
            if resp.status_code in (401, 429):
                resp.raise_for_status()
            if resp.status_code != 200:
                if not items:
                    logger.warning("Oura %s returned %s", base_endpoint, resp.status_code)
                    return None
                break
            body = resp.json()
            if not isinstance(body, dict):
                return body if not items else {"data": items}
            items.extend(body.get("data") or [])
            next_token = body.get("next_token")
            if not next_token:
                break
        return {"data": items}

    def _parse_oura_bundle(
        self, bundle: Dict[str, Any]
    ) -> tuple[List[InstantaneousMeasurement], List[CumulativeMeasurement], List[DurationMeasurement]]:
        inst: List[InstantaneousMeasurement] = []
        cum: List[CumulativeMeasurement] = []
        dur: List[DurationMeasurement] = []

        if "sleep" in bundle:
            s_inst, s_dur = self._parse_sleep(bundle["sleep"])
            inst.extend(s_inst)
            dur.extend(s_dur)

        if "daily_readiness" in bundle:
            inst.extend(self._parse_daily_readiness(bundle["daily_readiness"]))

        workout_windows: List[tuple[float, float]] = []
        if "workout" in bundle:
            w_cum, w_dur = self._parse_workouts(bundle["workout"])
            cum.extend(w_cum)
            dur.extend(w_dur)
            workout_windows = [
                (d.startTime.timestamp(), d.endTime.timestamp())
                for d in w_dur
                if d.type == "EXERCISE_TIME"
            ]

        if "heartrate" in bundle:
            inst.extend(self._parse_heart_rate(bundle["heartrate"], workout_windows=workout_windows))

        if "daily_spo2" in bundle:
            inst.extend(self._parse_spo2(bundle["daily_spo2"]))

        return inst, cum, dur

    def _parse_sleep(
        self, data: Any
    ) -> tuple[List[InstantaneousMeasurement], List[DurationMeasurement]]:
        inst: List[InstantaneousMeasurement] = []
        dur: List[DurationMeasurement] = []

        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

        for item in items:
            if not isinstance(item, dict):
                continue

            start_str = item.get("bedtime_start")
            end_str = item.get("bedtime_end")
            if not (start_str and end_str):
                continue

            try:
                start_dt = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
                end_dt = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
            except Exception:
                continue

            total_sec = float(item.get("total_sleep_duration", (end_dt - start_dt).total_seconds()))
            meta = {
                "provider": "oura",
                "documentId": str(item.get("id", "")),
                "type": item.get("type", "long_sleep"),
            }

            dur.append(
                DurationMeasurement(
                    type="SLEEP",
                    value=float(total_sec) / 60.0,
                    unit="MINUTE",
                    startTime=start_dt,
                    endTime=end_dt,
                    durationMinutes=float(total_sec) / 60.0,
                    metadata=meta,
                )
            )

            # Sleep stages -> Oura timeline strings (30s or 5m) for hypnograms
            phase_str, step_sec = "", 0
            for field, sec_per_char in (
                ("sleep_phase_30_sec", 30),
                ("sleep_phase_5_min", 300),
                ("sleep_phase_5_minute", 300),
            ):
                candidate = str(item.get(field) or "").strip()
                if candidate:
                    phase_str, step_sec = candidate, sec_per_char
                    break
            phase_map = {"1": "SLEEP_DEEP", "2": "SLEEP_LIGHT", "3": "SLEEP_REM", "4": "SLEEP_AWAKE"}
            added_stage_blocks = False
            if phase_str:
                idx = 0
                n = len(phase_str)
                while idx < n:
                    ch = phase_str[idx]
                    end_idx = idx + 1
                    while end_idx < n and phase_str[end_idx] == ch:
                        end_idx += 1
                    stage_type = phase_map.get(ch)
                    if stage_type:
                        b_start = start_dt + timedelta(seconds=step_sec * idx)
                        b_end = min(end_dt, start_dt + timedelta(seconds=step_sec * end_idx))
                        if b_end > b_start:
                            mins = round((b_end - b_start).total_seconds() / 60.0, 6)
                            dur.append(
                                DurationMeasurement(
                                    type=stage_type,
                                    value=mins,
                                    unit="MINUTE",
                                    startTime=b_start,
                                    endTime=b_end,
                                    durationMinutes=mins,
                                    metadata=meta,
                                )
                            )
                            added_stage_blocks = True
                    idx = end_idx

            if not added_stage_blocks:
                for field, stage_type in (
                    ("deep_sleep_duration", "SLEEP_DEEP"),
                    ("light_sleep_duration", "SLEEP_LIGHT"),
                    ("rem_sleep_duration", "SLEEP_REM"),
                    ("awake_time", "SLEEP_AWAKE"),
                ):
                    sec = item.get(field)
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

            # Sleep score and efficiency
            score = item.get("score") or item.get("efficiency")
            if isinstance(score, (int, float)):
                inst.append(
                    InstantaneousMeasurement(
                        type="SLEEP_SCORE",
                        timestamp=end_dt,
                        value=float(score),
                        unit="SCORE",
                        metadata={**meta, "efficiency": item.get("efficiency")},
                    )
                )

            # Sleep resting or lowest heart rate
            lowest_hr = item.get("lowest_heart_rate")
            if isinstance(lowest_hr, (int, float)):
                inst.append(
                    InstantaneousMeasurement(
                        type="RESTING_HEART_RATE",
                        timestamp=end_dt,
                        value=float(lowest_hr),
                        unit="count/min",
                        metadata={**meta, "metric": "lowest_sleep_heart_rate"},
                    )
                )

            # Average HRV during sleep (RMSSD)
            avg_hrv = item.get("average_hrv")
            if isinstance(avg_hrv, (int, float)):
                inst.append(
                    InstantaneousMeasurement(
                        type="HEART_RATE_VARIABILITY",
                        timestamp=end_dt,
                        value=float(avg_hrv),
                        unit="ms",
                        metadata={**meta, "metric": "average_sleep_hrv_rmssd"},
                    )
                )

        return inst, dur

    def _parse_daily_readiness(self, data: Any) -> List[InstantaneousMeasurement]:
        inst: List[InstantaneousMeasurement] = []
        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

        for item in items:
            if not isinstance(item, dict):
                continue

            day_str = item.get("day")
            if not day_str:
                continue

            try:
                ts = datetime.fromisoformat(f"{day_str}T08:00:00+00:00")
            except Exception:
                ts = datetime.now(timezone.utc)

            score = item.get("score")
            meta = {
                "provider": "oura",
                "granularity": "daily",
                "temperature_deviation": item.get("temperature_deviation"),
                "temperature_trend_deviation": item.get("temperature_trend_deviation"),
            }

            if isinstance(score, (int, float)):
                inst.append(
                    InstantaneousMeasurement(
                        type="RECOVERY_SCORE",
                        timestamp=ts,
                        value=float(score),
                        unit="SCORE",
                        metadata=meta,
                    )
                )

            # Resting heart rate if included
            rhr = item.get("resting_heart_rate")
            if isinstance(rhr, (int, float)):
                inst.append(
                    InstantaneousMeasurement(
                        type="RESTING_HEART_RATE",
                        timestamp=ts,
                        value=float(rhr),
                        unit="count/min",
                        metadata={"provider": "oura", "granularity": "daily"},
                    )
                )

        return inst

    # Priority for overlapping Oura /usercollection/heartrate streams
    _HR_SOURCE_PRIORITY: Dict[str, int] = {
        "workout": 4,
        "live": 3,
        "session": 2,
        "awake": 1,
        "rest": 1,
        "sleep": 1,
    }

    @staticmethod
    def _merge_intervals(raw_intervals: List[tuple[float, float]]) -> List[tuple[float, float]]:
        if not raw_intervals:
            return []
        ordered = sorted(raw_intervals)
        merged: List[tuple[float, float]] = [ordered[0]]
        for start, end in ordered[1:]:
            prev_start, prev_end = merged[-1]
            if start <= prev_end:
                merged[-1] = (prev_start, max(prev_end, end))
            else:
                merged.append((start, end))
        return merged

    @classmethod
    def _build_stream_intervals(
        cls,
        timestamps: List[float],
        extra_windows: Optional[List[tuple[float, float]]] = None,
    ) -> List[tuple[float, float]]:
        """Derive active-stream windows from observed sampling cadence and optional explicit workout bounds"""
        if not timestamps:
            return []
        sorted_ts = sorted(timestamps)
        diffs = [t2 - t1 for t1, t2 in zip(sorted_ts, sorted_ts[1:]) if t2 > t1]
        if diffs:
            step = float(median(diffs))
            max_gap = 4.0 * step
            pad = max(1.0, step)
        else:
            max_gap = 0.0
            pad = 1.0

        intervals: List[tuple[float, float]] = []
        seg_start = sorted_ts[0]
        seg_end = sorted_ts[0]
        for ts in sorted_ts[1:]:
            if ts - seg_end <= max_gap:
                seg_end = ts
            else:
                intervals.append((seg_start - pad, seg_end + pad))
                seg_start = ts
                seg_end = ts
        intervals.append((seg_start - pad, seg_end + pad))

        # Only activate explicit workout bounds
        if extra_windows:
            for w_start, w_end in extra_windows:
                if w_end <= w_start:
                    continue
                intervals.append((w_start - pad, w_end + pad))

        return cls._merge_intervals(intervals)

    @staticmethod
    def _filter_active_workout_windows(
        workout_windows: List[tuple[float, float]],
        workout_ts: List[float],
    ) -> List[tuple[float, float]]:
        """Keep only workout intervals that actually contain workout-priority HR samples"""
        if not workout_windows or not workout_ts:
            return []
        sorted_w_ts = sorted(workout_ts)
        active: List[tuple[float, float]] = []
        for w_start, w_end in workout_windows:
            if w_end <= w_start:
                continue
            pos = bisect_left(sorted_w_ts, w_start)
            if pos < len(sorted_w_ts) and sorted_w_ts[pos] <= w_end:
                active.append((w_start, w_end))
        return active

    @staticmethod
    def _ts_in_intervals(ts: float, intervals: List[tuple[float, float]], starts: List[float]) -> bool:
        idx = bisect_right(starts, ts) - 1
        return idx >= 0 and ts <= intervals[idx][1]

    def _parse_heart_rate(
        self,
        data: Any,
        workout_windows: Optional[List[tuple[float, float]]] = None,
    ) -> List[InstantaneousMeasurement]:
        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

        parsed: List[tuple[datetime, float, float, str, int]] = []
        for item in items:
            if not isinstance(item, dict):
                continue

            bpm = item.get("bpm")
            ts_str = item.get("timestamp")
            if bpm is None or not ts_str:
                continue

            try:
                ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                source = str(item.get("source") or "awake").strip().lower() or "awake"
                priority = self._HR_SOURCE_PRIORITY.get(source, 1)
                parsed.append((ts, ts.timestamp(), float(bpm), source, priority))
            except Exception:
                continue

        if not parsed:
            return []

        distinct_priorities = {p[4] for p in parsed}
        higher_windows_by_prio: Dict[int, tuple[List[tuple[float, float]], List[float]]] = {}
        if len(distinct_priorities) > 1:
            workout_prio = self._HR_SOURCE_PRIORITY["workout"]
            active_workout_windows = self._filter_active_workout_windows(
                workout_windows or [],
                [p[1] for p in parsed if p[4] >= workout_prio],
            )
            for prio in distinct_priorities:
                higher_ts = [p[1] for p in parsed if p[4] > prio]
                if higher_ts:
                    # Only attach explicit workout bounds to streams below workout priority
                    extra = active_workout_windows if (active_workout_windows and prio < workout_prio) else None
                    intervals = self._build_stream_intervals(higher_ts, extra_windows=extra)
                    higher_windows_by_prio[prio] = (intervals, [iv[0] for iv in intervals])

        inst: List[InstantaneousMeasurement] = []
        dropped = 0
        for ts, ts_epoch, bpm_val, source, priority in parsed:
            window = higher_windows_by_prio.get(priority)
            if window and self._ts_in_intervals(ts_epoch, window[0], window[1]):
                dropped += 1
                continue
            inst.append(
                InstantaneousMeasurement(
                    type="HEART_RATE",
                    timestamp=ts,
                    value=bpm_val,
                    unit="count/min",
                    metadata={"provider": "oura", "source": source},
                )
            )

        if dropped:
            logger.debug(
                "Filtered %d lower-priority overlapping Oura HR points during higher-priority stream windows",
                dropped,
            )

        return inst

    def _parse_workouts(
        self, data: Any
    ) -> tuple[List[CumulativeMeasurement], List[DurationMeasurement]]:
        cum: List[CumulativeMeasurement] = []
        dur: List[DurationMeasurement] = []

        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

        for item in items:
            if not isinstance(item, dict):
                continue

            start_str = item.get("start_datetime")
            end_str = item.get("end_datetime")
            if not (start_str and end_str):
                continue

            try:
                start_dt = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
                end_dt = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
            except Exception:
                continue

            duration_sec = (end_dt - start_dt).total_seconds()
            sport = str(item.get("activity", "WORKOUT")).upper()
            meta = {
                "sport": sport,
                "provider": "oura",
                "intensity": item.get("intensity", "moderate"),
            }

            if duration_sec > 0:
                dur.append(
                    DurationMeasurement(
                        type="EXERCISE_TIME",
                        value=float(duration_sec) / 60.0,
                        unit="MINUTE",
                        startTime=start_dt,
                        endTime=end_dt,
                        durationMinutes=float(duration_sec) / 60.0,
                        metadata=meta,
                    )
                )

            # Calories
            cal = item.get("calories")
            if isinstance(cal, (int, float)) and cal > 0:
                cum.append(
                    CumulativeMeasurement(
                        type="ACTIVE_ENERGY_BURNED",
                        value=float(cal),
                        unit="kcal",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        metadata=meta,
                    )
                )

            # Distance
            dist = item.get("distance")
            if isinstance(dist, (int, float)) and dist > 0:
                cum.append(
                    CumulativeMeasurement(
                        type="DISTANCE_WALKING_RUNNING",
                        value=float(dist),
                        unit="m",
                        periodStart=start_dt,
                        periodEnd=end_dt,
                        duration=max(0, int((end_dt - start_dt).total_seconds())),
                        metadata=meta,
                    )
                )

        return cum, dur

    def _parse_spo2(self, data: Any) -> List[InstantaneousMeasurement]:
        inst: List[InstantaneousMeasurement] = []
        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

        for item in items:
            if not isinstance(item, dict):
                continue

            day_str = item.get("day")
            pct_obj = item.get("spo2_percentage", {})
            avg_spo2 = pct_obj.get("average") if isinstance(pct_obj, dict) else None

            if day_str and isinstance(avg_spo2, (int, float)):
                try:
                    ts = datetime.fromisoformat(f"{day_str}T07:00:00+00:00")
                except Exception:
                    ts = datetime.now(timezone.utc)

                inst.append(
                    InstantaneousMeasurement(
                        type="OXYGEN_SATURATION",
                        timestamp=ts,
                        value=float(avg_spo2),
                        unit="%",
                        metadata={"provider": "oura", "granularity": "daily"},
                    )
                )

        return inst

    def _parse_daily_activity(self, data: Any) -> List[CumulativeMeasurement]:
        cum: List[CumulativeMeasurement] = []
        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for item in items:
            if not isinstance(item, dict):
                continue
            day_str = item.get("day")
            steps = item.get("steps")
            if not day_str or not isinstance(steps, (int, float)) or steps <= 0:
                continue
            try:
                p_start = datetime.fromisoformat(f"{day_str}T00:00:00+00:00")
            except Exception:
                continue
            p_end = p_start + timedelta(days=1)
            cum.append(
                CumulativeMeasurement(
                    type="STEPS",
                    value=float(steps),
                    unit="count",
                    periodStart=p_start,
                    periodEnd=p_end,
                    duration=86400,
                    metadata={"provider": "oura", "granularity": "daily"},
                )
            )
        return cum

    def _parse_vo2_max(self, data: Any) -> List[InstantaneousMeasurement]:
        inst: List[InstantaneousMeasurement] = []
        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for item in items:
            if not isinstance(item, dict):
                continue
            val = item.get("vo2_max")
            if not isinstance(val, (int, float)) or val <= 0:
                continue
            ts_raw = item.get("timestamp")
            day_str = item.get("day")
            try:
                if ts_raw:
                    ts = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                elif day_str:
                    ts = datetime.fromisoformat(f"{day_str}T12:00:00+00:00")
                else:
                    continue
            except Exception:
                continue
            inst.append(
                InstantaneousMeasurement(
                    type="VO2_MAX",
                    timestamp=ts,
                    value=float(val),
                    unit="mL/kg/min",
                    metadata={"provider": "oura"},
                )
            )
        return inst

    def verify_webhook_request(self, headers: Mapping[str, str], raw_body: bytes) -> None:
        if not raw_body:
            return
        lowered = {str(k).lower(): str(v) for k, v in headers.items()}
        signature = lowered.get("x-oura-signature", "").strip()
        timestamp = lowered.get("x-oura-timestamp", "").strip()
        settings = get_settings()
        if not settings.oura_webhook_verification_token.strip() and not signature:
            return
        if not signature or not timestamp:
            raise PermissionError("Missing Oura webhook signature or timestamp headers")
        secret = settings.oura_client_secret.strip()
        if not secret:
            raise PermissionError("OURA_CLIENT_SECRET is not configured for webhook verification")
        expected = hmac.new(
            secret.encode("utf-8"),
            timestamp.encode("utf-8") + raw_body,
            hashlib.sha256,
        ).hexdigest().upper()
        if not hmac.compare_digest(expected, signature.upper()):
            raise PermissionError("Invalid Oura webhook signature")

    def handle_webhook_handshake(
        self,
        data: Any,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
    ) -> Optional[Dict[str, Any]]:
        challenge = query_params.get("challenge")
        if not challenge:
            return None
        expected_token = get_settings().oura_webhook_verification_token.strip()
        if expected_token:
            provided_token = str(query_params.get("verification_token") or "")
            if not hmac.compare_digest(provided_token, expected_token):
                raise PermissionError("Invalid Oura webhook verification_token")
        return {"challenge": challenge}

    def extract_webhook_pull_targets(self, data: Any) -> List[WebhookPullTarget]:
        items = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        targets: List[WebhookPullTarget] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            user_id = str(item.get("user_id") or "").strip()
            if not user_id:
                continue
            event_type = str(item.get("event_type") or "").strip().lower()
            operation = "DELETE" if event_type == "delete" else "UPSERT"
            data_type = item.get("data_type")
            targets.append(
                WebhookPullTarget(
                    provider_user_id=user_id,
                    start_time=None,
                    end_time=None,
                    data_types=[str(data_type)] if data_type else None,
                    operation=operation,
                )
            )
        return targets

    async def renew_expiring_webhook_subscriptions(self, renew_within_days: int = 30) -> int:
        """Renews Oura webhook subscriptions expiring within renew_within_days days"""
        settings = get_settings()
        client_id = settings.oura_client_id.strip()
        client_secret = settings.oura_client_secret.strip()
        if not client_id or not client_secret or not settings.oura_webhook_verification_token.strip():
            return 0

        headers = {
            "x-client-id": client_id,
            "x-client-secret": client_secret,
            "Accept": "application/json",
        }
        base = self.base_url.rstrip("/")
        now = datetime.now(timezone.utc)
        threshold = timedelta(days=max(1, renew_within_days))
        renewed = 0

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{base}/webhook/subscription", headers=headers)
            if resp.status_code != 200:
                logger.warning("Failed to list Oura webhook subscriptions: HTTP %s", resp.status_code)
                return 0
            subs = resp.json()
            if not isinstance(subs, list):
                return 0
            for sub in subs:
                if not isinstance(sub, dict):
                    continue
                sub_id = str(sub.get("id") or "").strip()
                exp_raw = str(sub.get("expiration_time") or "").strip()
                if not sub_id or not exp_raw:
                    continue
                try:
                    exp_dt = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
                if (exp_dt - now) >= threshold:
                    continue
                r_renew = await client.put(f"{base}/webhook/subscription/renew/{sub_id}", headers=headers)
                if r_renew.status_code == 200:
                    renewed += 1
                else:
                    logger.warning(
                        "Failed to renew Oura webhook subscription %s: HTTP %s",
                        sub_id,
                        r_renew.status_code,
                    )
        if renewed:
            logger.info("Auto-renewed %d Oura webhook subscription(s)", renewed)
        return renewed

    def parse_webhook_payload(
        self,
        data: Dict[str, Any],
        resolve_patient_id: Callable[[str], Optional[str]],
        default_patient_id: Optional[str] = None,
    ) -> List[IngestPayload]:
        logger.info("Received Oura webhook notification: %s", data)
        return []
