import asyncio
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Dict, Any, Iterable, Iterator, Mapping, Optional, List, Callable
import httpx
from ..models import IngestPayload, SourceRecord, format_utc_offset

logger = logging.getLogger(__name__)

STANDARD_BACKFILL_DAY_PRESETS: tuple[int, ...] = (7, 30, 90)


def iter_time_chunks(
    start_time: datetime, end_time: datetime, chunk_seconds: int
) -> List[tuple[datetime, datetime]]:
    """Splits [start_time, end_time] into chunks of at most chunk_seconds"""
    if start_time >= end_time or chunk_seconds <= 0:
        return []
    chunks: List[tuple[datetime, datetime]] = []
    cursor = start_time
    step = timedelta(seconds=chunk_seconds)
    while cursor < end_time:
        nxt = min(cursor + step, end_time)
        chunks.append((cursor, nxt))
        cursor = nxt
    return chunks


def _payload_measurement_count(payload: IngestPayload) -> int:
    m = payload.measurements
    return len(m.instantaneous) + len(m.cumulative) + len(m.duration) + len(m.waveforms)


def payload_latest_timestamp(payload: IngestPayload) -> Optional[datetime]:
    """Returns the latest UTC timestamp across intraday/event measurements in IngestPayload
    """
    m = payload.measurements
    latest: Optional[datetime] = None
    for item in (*m.instantaneous, *m.cumulative, *m.duration, *m.waveforms):
        meta = getattr(item, "metadata", None)
        if isinstance(meta, dict) and meta.get("granularity") == "daily":
            continue
        for attr in ("timestamp", "endTime", "startTime"):
            val = getattr(item, attr, None)
            if isinstance(val, datetime):
                utc_val = val.astimezone(timezone.utc) if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
                if latest is None or utc_val > latest:
                    latest = utc_val
    return latest


@dataclass(frozen=True)
class WebhookPullTarget:
    """Target user/time window extracted from a notify-only webhook ping"""

    provider_user_id: str
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    data_types: Optional[List[str]] = None
    operation: str = "UPSERT"


_DEVICE_MODEL_KEYS = (
    "deviceName",
    "device_name",
    "deviceNames",
    "device_names",
    "deviceModel",
    "device_model",
    "modelName",
    "model_name",
    "productName",
    "product_name",
    "device",
    "model",
    "hardware_type",
    "generation",
)

_IGNORED_DEVICE_STRINGS = frozenset({"unknown", "none", "null", "n/a", "manual", "other"})


def _clean_device_str(val: Any) -> Optional[str]:
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    if (
        not cleaned
        or len(cleaned) > 128
        or cleaned.isdigit()
        or cleaned.lower() in _IGNORED_DEVICE_STRINGS
    ):
        return None
    return cleaned


def extract_device_model(obj: Any, _depth: int = 0) -> Optional[str]:
    """Extracts a wearable device/model name from raw provider payloads"""
    if _depth > 3 or obj is None:
        return None
    if isinstance(obj, dict):
        for key in _DEVICE_MODEL_KEYS:
            val = obj.get(key)
            cleaned = _clean_device_str(val)
            if cleaned:
                return cleaned
            if isinstance(val, list):
                names: List[str] = []
                for entry in val[:10]:
                    name = _clean_device_str(entry) or (
                        extract_device_model(entry, _depth + 1) if isinstance(entry, dict) else None
                    )
                    if name and name not in names:
                        names.append(name)
                if names:
                    return ", ".join(names)
            elif isinstance(val, dict):
                nested = extract_device_model(val, _depth + 1)
                if nested:
                    return nested
        for v in obj.values():
            if isinstance(v, (dict, list)):
                nested = extract_device_model(v, _depth + 1)
                if nested:
                    return nested
    elif isinstance(obj, list):
        for item in obj[:25]:
            nested = extract_device_model(item, _depth + 1)
            if nested:
                return nested
    return None


def attach_source_device_id(collections: tuple[List[Any], ...], device_model: Optional[str]) -> None:
    """Sets sourceDeviceId on measurements that do not already carry one"""
    if not device_model:
        return
    for collection in collections:
        for m in collection:
            if getattr(m, "sourceDeviceId", None) is None:
                m.sourceDeviceId = device_model


def parse_utc_offset(value: Any) -> Optional[timedelta]:
    """Reads seconds (3600), a duration ("3600s") or an offset ("+01:00")"""
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    if match := re.fullmatch(r"([+-])(\d{2}):(\d{2})", text):
        offset = timedelta(hours=int(match[2]), minutes=int(match[3]))
        return -offset if match[1] == "-" else offset
    if match := re.fullmatch(r"([+-]?\d{1,6})(?:\.0+)?s?", text):
        return timedelta(seconds=int(match[1]))
    return None


def keep_local_offset(
    items: Iterable[Any], offset_of: Callable[[Any], Any], *collections: List[Any]
) -> Iterator[Any]:
    """Yields provider items and sets their local UTC offset on the readings built from them"""
    for item in items:
        before = [len(c) for c in collections]
        yield item
        offset = format_utc_offset(parse_utc_offset(offset_of(item))) if isinstance(item, dict) else None
        if offset is None:
            continue
        for collection, start in zip(collections, before):
            for reading in collection[start:]:
                if isinstance(reading, SourceRecord) and reading.localUtcOffset is None:
                    reading.localUtcOffset = offset


class BaseCloudProvider(ABC):
    """Abstract base class for all cloud wearable providers (Garmin, Fitbit, etc.)"""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Unique identifier of the provider (e.g. 'garmin', 'fitbit')"""
        pass

    @abstractmethod
    async def validate_credentials(self, credentials: Dict[str, Any]) -> bool:
        """Validates whether the provided tokens or credentials are valid"""
        pass

    @abstractmethod
    async def fetch_telemetry(
        self,
        patient_id: str,
        credentials: Dict[str, Any],
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> IngestPayload:
        """Fetches telemetry data from the provider cloud and normalizes it into IngestPayload"""
        pass

    def generate_pkce_pair(self) -> tuple[str, str]:
        """Generates a (code_verifier, code_challenge) pair for OAuth 2.0 PKCE"""
        raise NotImplementedError(f"OAuth 2.0 PKCE is not implemented for {self.provider_name}")

    def build_authorization_url(
        self,
        state: str,
        code_challenge: str,
        redirect_uri: Optional[str] = None,
    ) -> str:
        """Builds the OAuth 2.0 user authorization URL"""
        raise NotImplementedError(f"OAuth 2.0 authorization is not implemented for {self.provider_name}")

    async def exchange_code_for_token(
        self,
        code: str,
        code_verifier: str,
        redirect_uri: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Exchanges an OAuth 2.0 authorization code for access and refresh tokens"""
        raise NotImplementedError(f"OAuth 2.0 token exchange is not implemented for {self.provider_name}")

    async def refresh_access_token(self, refresh_token: str) -> Dict[str, Any]:
        """Refreshes an expired OAuth 2.0 access token using a refresh token"""
        raise NotImplementedError(f"OAuth 2.0 token refresh is not implemented for {self.provider_name}")

    async def fetch_user_info(self, access_token: str) -> Dict[str, Any]:
        """Fetches the provider's unique userId and granted permissions for the authorized user"""
        raise NotImplementedError(f"User info lookup is not implemented for {self.provider_name}")

    async def deregister_user(self, access_token: str) -> bool:
        """Deregisters/disconnects a user's registration at the provider"""
        return True

    def verify_webhook_headers(self, headers: Mapping[str, str]) -> None:
        """Validates provider-specific webhook headers; raises PermissionError if rejected"""
        return

    def verify_webhook_request(self, headers: Mapping[str, str], raw_body: bytes) -> None:
        """Validates an incoming webhook request (headers and optional raw body); raises PermissionError if rejected"""
        self.verify_webhook_headers(headers)

    def handle_webhook_handshake(
        self,
        data: Any,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
    ) -> Optional[Dict[str, Any]]:
        """Handles provider endpoint verification challenges/handshakes; return response dict when handled"""
        return None

    def extract_webhook_pull_targets(self, data: Any) -> List[WebhookPullTarget]:
        """Extracts notify-only REST pull targets from webhook pings (no embedded telemetry)"""
        return []

    async def fetch_webhook_telemetry(
        self,
        *,
        patient_id: str,
        credentials: Dict[str, Any],
        target: WebhookPullTarget,
    ) -> IngestPayload:
        """Fetches telemetry for a notify-only webhook target; subclasses may scope by target.data_types"""
        return await self.fetch_telemetry(
            patient_id=patient_id,
            credentials=credentials,
            start_time=target.start_time,
            end_time=target.end_time,
        )

    supports_historical_backfill: bool = True
    backfill_mode: str = "pull"  # "pull" (REST fetch) or "webhook" (async push)
    supports_periodic_sync: bool = True
    max_backfill_days: int = 90
    backfill_chunk_days: int = 7
    pre_auth_history_supported: bool = True
    requires_historical_permission: bool = False

    def is_backfill_enabled(self) -> bool:
        """Returns whether historical backfill is currently enabled for this provider"""
        return self.supports_historical_backfill

    def is_pre_auth_history_allowed(self) -> bool:
        """Returns whether requesting data recorded before account linking is allowed"""
        return self.is_backfill_enabled() and self.pre_auth_history_supported

    def get_backfill_day_options(self) -> List[int]:
        """Returns sorted day presets capped to this providers max_backfill_days"""
        max_days = max(1, int(self.max_backfill_days))
        options = [d for d in STANDARD_BACKFILL_DAY_PRESETS if d <= max_days]
        if not options or (max_days not in options and max_days < STANDARD_BACKFILL_DAY_PRESETS[-1]):
            options.append(max_days)
        return sorted(set(options))

    def has_historical_permission(self, permissions: Optional[List[str]]) -> bool:
        """Returns whether granted user permissions permit historical backfill"""
        return True

    async def request_backfill(
        self,
        *,
        patient_id: str,
        access_token: str,
        start_time: datetime,
        end_time: datetime,
        data_types: Optional[List[str]] = None,
        chunk_days: int = 7,
        delay_seconds: float = 0.5,
        max_attempts: int = 3,
        should_skip_window: Optional[Callable[[str], tuple[bool, Optional[str]]]] = None,
        record_window: Optional[Callable[..., Any]] = None,
        publish_payload: Optional[Callable[[IngestPayload], Awaitable[bool]]] = None,
    ) -> Dict[str, Any]:
        """Generic chunked REST-pull backfill based on fetch_telemetry()"""
        capped_days = max(1, min(int(self.backfill_chunk_days), int(chunk_days)))
        chunks = iter_time_chunks(start_time, end_time, capped_days * 86400)

        triggered: List[str] = []
        already_requested: List[str] = []
        skipped: Dict[str, str] = {}
        failed: Dict[str, str] = {}
        auth_failed = False
        rate_limited = False
        records_published = 0
        latest_data_ts: Optional[datetime] = None

        if not chunks:
            return {
                "status": "skipped",
                "triggered": triggered,
                "already_requested": already_requested,
                "skipped": {"window": "empty_time_range"},
                "failed": failed,
                "auth_failed": False,
                "rate_limited": False,
                "records_published": 0,
                "latest_data_at": None,
            }

        any_synced = False
        skip_reasons: List[str] = []

        for chunk_idx, (chunk_start, chunk_end) in enumerate(chunks):
            start_ts = int(chunk_start.timestamp())
            end_ts = int(chunk_end.timestamp())
            window_key = f"{self.provider_name}:{patient_id}:telemetry:{start_ts}:{end_ts}"

            if should_skip_window is not None:
                should_skip, reason = should_skip_window(window_key)
                if should_skip:
                    skip_reasons.append(reason or "already_processed")
                    continue

            if chunk_idx > 0 and delay_seconds > 0:
                await asyncio.sleep(delay_seconds)

            try:
                payload = await self.fetch_telemetry(
                    patient_id=patient_id,
                    credentials={"token": access_token, "access_token": access_token},
                    start_time=chunk_start,
                    end_time=chunk_end,
                )
                count = _payload_measurement_count(payload)
                if count > 0:
                    if publish_payload is not None:
                        await publish_payload(payload)
                    records_published += count
                    payload_ts = payload_latest_timestamp(payload)
                    if payload_ts is not None and (latest_data_ts is None or payload_ts > latest_data_ts):
                        latest_data_ts = payload_ts
                if record_window is not None:
                    record_window(
                        window_key,
                        status="triggered",
                        status_code=200,
                        max_attempts=max_attempts,
                    )
                any_synced = True
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response is not None else 0
                detail = (exc.response.text[:200] if exc.response is not None else str(exc))
                if status_code in (401, 403):
                    auth_failed = True
                    failed["telemetry"] = f"HTTP {status_code}: {detail}"
                    break
                if status_code == 429:
                    rate_limited = True
                    failed["telemetry"] = f"HTTP 429 rate limited: {detail}"
                    if record_window is not None:
                        record_window(
                            window_key,
                            status="failed",
                            status_code=429,
                            error=detail,
                            max_attempts=max_attempts,
                        )
                    break
                failed["telemetry"] = f"HTTP {status_code}: {detail}"
                if record_window is not None:
                    record_window(
                        window_key,
                        status="failed",
                        status_code=status_code,
                        error=detail,
                        max_attempts=max_attempts,
                    )
            except Exception as exc:
                logger.warning(
                    "Backfill chunk failed for %s (%s): %s",
                    self.provider_name,
                    patient_id,
                    exc,
                )
                failed["telemetry"] = str(exc)
                if record_window is not None:
                    record_window(
                        window_key,
                        status="failed",
                        error=str(exc),
                        max_attempts=max_attempts,
                    )

        if any_synced:
            triggered.append("telemetry")
        elif skip_reasons and "telemetry" not in failed:
            skipped["telemetry"] = skip_reasons[0]

        if triggered and not failed:
            status = "synced"
        elif triggered and failed:
            status = "partial"
        elif failed:
            status = "failed"
        else:
            status = "skipped"

        return {
            "status": status,
            "triggered": triggered,
            "already_requested": already_requested,
            "skipped": skipped,
            "failed": failed,
            "auth_failed": auth_failed,
            "rate_limited": rate_limited,
            "records_published": records_published,
            "latest_data_at": latest_data_ts.isoformat() if latest_data_ts else None,
        }

    def parse_webhook_payload(
        self,
        data: Any,
        resolve_patient_id: Callable[[str], Optional[str]],
        default_patient_id: Optional[str] = None,
    ) -> List[IngestPayload]:
        """Parses an incoming webhook push payload into one or more normalized IngestPayloads"""
        return []

    def is_connection_available(self, settings: Any) -> bool:
        """Whether this provider has the credentials/config required for cloud linking."""
        return True

    def split_ingest_batches(self, payload: IngestPayload) -> List[Dict[str, Any]]:
        """Splits a normalized IngestPayload into Kafka-ready JSON batch dicts."""
        return [payload.model_dump(mode="json")]
