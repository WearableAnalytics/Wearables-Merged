import asyncio
import json
import logging
import os
import secrets
import zlib
from contextlib import asynccontextmanager, suppress
from datetime import datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional
import httpx
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import BackgroundTasks, Response, Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, HTMLResponse

from .models import (
    HistoryBackfillRequest,
    HistoryBackfillResponse,
    OAuthInitRequest,
    PreAuthConsentRequest,
    SyncPreferencesRequest,
    SyncRequest,
    SyncResponse,
)
from .polar_events import accept_notification, publish_readings, run_polar_worker
from .providers import get_provider, get_provider_aliases, list_available_providers
from .providers.base import WebhookPullTarget, _payload_measurement_count, payload_latest_timestamp
from .kafka_publisher import get_publisher, CloudKafkaPublisher
from .outbox import OutboxFullError, OutboxQueue, OutboxWorker, get_outbox
from .storage import get_store, ConnectionStore
from .config import get_settings
from .internal_server import start_internal_server
from .security import (
    assert_patient_matches,
    extract_patient_id,
    verify_case_verification_token,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def _get_service_version() -> str:
    if os.getenv("SERVICE_VERSION"):
        return os.environ["SERVICE_VERSION"]
    v_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "VERSION")
    if os.path.isfile(v_file):
        try:
            with open(v_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return "0.2.0"


settings = get_settings()
_root_path = os.getenv("ROOT_PATH", "/cloud" if "wearables.charite.de" in settings.public_base_url else "")
_enable_docs = os.getenv("ENABLE_DOCS", "true").lower() == "true"

def _resolve_outbox() -> OutboxQueue:
    override = app.dependency_overrides.get(get_outbox)
    return override() if override is not None else get_outbox()


def _resolve_publish_fn():
    override = app.dependency_overrides.get(get_publisher)
    pub = override() if override is not None else get_publisher()
    return lambda payload: pub.publish_payload(payload)


outbox_worker = OutboxWorker(_resolve_outbox, _resolve_publish_fn)


async def _publish_or_enqueue_payload(
    payload,
    publisher: CloudKafkaPublisher,
    outbox: OutboxQueue,
) -> bool:
    """Publishes single normalized IngestPayload on Kafka, falling back to disk outbox"""
    batches: list[dict[str, Any]]
    provider_key = (payload.sourcePlatform or payload.deviceInfo.platform or "").lower()
    if "polar" in provider_key:
        batches = get_provider("polar").split_ingest_batches(payload)
    else:
        batches = [payload.model_dump(mode="json")]
    published = 0
    if not await asyncio.to_thread(outbox.has_pending):
        fast_timeout = get_settings().kafka_webhook_fast_timeout
        published = await asyncio.to_thread(
            _publish_fast_path_sync, publisher, batches, fast_timeout
        )
    if published == len(batches):
        return True
    await asyncio.to_thread(outbox.enqueue, batches[published:])
    outbox_worker.notify()
    return True


def _parse_utc_iso(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def run_periodic_sync_once(
    *,
    store: Optional[ConnectionStore] = None,
    publisher: Optional[CloudKafkaPublisher] = None,
    outbox: Optional[OutboxQueue] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Catches up all REST providers since their last_synced_at (for server downtime)"""
    runtime_settings = get_settings()
    active_store = store or get_store()
    active_publisher = publisher or get_publisher()
    active_outbox = outbox or get_outbox()
    effective_now = now or datetime.now(timezone.utc)
    overlap = timedelta(minutes=runtime_settings.periodic_sync_overlap_minutes)

    synced = 0
    skipped = 0
    failed = 0

    for conn in active_store.iter_connections_with_tokens():
        provider_name = (conn.get("provider") or "").lower()
        patient_id = conn.get("patient_id")
        if not provider_name or not patient_id or not conn.get("access_token"):
            skipped += 1
            continue
        try:
            provider = get_provider(provider_name)
        except ValueError:
            skipped += 1
            continue

        if provider_name == "polar":
            if not runtime_settings.polar_cloud_available:
                skipped += 1
                continue
            conn = active_store.get_connection("polar", patient_id)
            if not conn or conn.get("disconnecting") or conn["expires_at"] <= effective_now.timestamp():
                skipped += 1
                continue
            provider.set_device_timezone(conn.get("device_timezone"))
        if not provider.supports_periodic_sync:
            skipped += 1
            continue
        if conn.get("auth_status") == "reauth_required":
            skipped += 1
            continue

        since_raw = conn.get("last_synced_at") or conn.get("linked_at")
        if since_raw:
            try:
                since_dt = _to_utc_datetime(datetime.fromisoformat(since_raw), effective_now - timedelta(days=1))
            except ValueError:
                since_dt = effective_now - timedelta(days=1)
        else:
            since_dt = effective_now - timedelta(days=1)

        min_allowed = effective_now - timedelta(days=max(1, int(provider.max_backfill_days)))
        effective_start = max(since_dt - overlap, min_allowed)
        pending_catchup_dt = _parse_utc_iso(conn.get("pending_catchup_from"))
        pending_not_before_dt = _parse_utc_iso(conn.get("pending_catchup_not_before"))
        used_pending_catchup = False
        if pending_catchup_dt is not None and (
            pending_not_before_dt is None or effective_now >= pending_not_before_dt
        ):
            widened_start = max(pending_catchup_dt, min_allowed)
            if widened_start < effective_start:
                effective_start = widened_start
            used_pending_catchup = True
        if provider_name == "polar":
            effective_start = max(effective_start, datetime.fromisoformat(conn["linked_at"]))
        if effective_start >= effective_now:
            skipped += 1
            continue

        try:
            fresh_conn = await _ensure_fresh_connection(
                provider, active_store, provider_name, patient_id, conn
            )
            if fresh_conn.get("auth_status") == "reauth_required":
                failed += 1
                continue

            async def _publish_one(payload) -> bool:
                if provider_name == "polar":
                    _check_polar_link(active_store, patient_id, conn)
                return await _publish_or_enqueue_payload(payload, active_publisher, active_outbox)

            result = await provider.request_backfill(
                patient_id=patient_id,
                access_token=fresh_conn["access_token"],
                start_time=effective_start,
                end_time=effective_now,
                chunk_days=provider.backfill_chunk_days,
                delay_seconds=runtime_settings.garmin_backfill_delay_seconds,
                max_attempts=runtime_settings.garmin_sync_max_attempts,
                publish_payload=_publish_one,
            )

            refreshed: Optional[Dict[str, Any]] = None
            if result.get("auth_failed"):
                if fresh_conn.get("refresh_token"):
                    refreshed = await _ensure_fresh_connection(
                        provider, active_store, provider_name, patient_id, fresh_conn, force_refresh=True
                    )
                    if refreshed.get("access_token") != fresh_conn.get("access_token"):
                        result = await provider.request_backfill(
                            patient_id=patient_id,
                            access_token=refreshed["access_token"],
                            start_time=effective_start,
                            end_time=effective_now,
                            chunk_days=provider.backfill_chunk_days,
                            delay_seconds=runtime_settings.garmin_backfill_delay_seconds,
                            max_attempts=runtime_settings.garmin_sync_max_attempts,
                            publish_payload=_publish_one,
                        )
                if result.get("auth_failed"):
                    active_store.mark_auth_failed(
                        provider_name,
                        patient_id,
                        "Provider rejected OAuth token (401)",
                    )
                    failed += 1
                    continue

            if result.get("status") in ("synced", "triggered"):
                if provider_name == "polar":
                    _check_polar_link(active_store, patient_id, conn)
                active_store.clear_auth_failed(provider_name, patient_id)
                active_store.update_last_synced_at(provider_name, patient_id, effective_now)
                if used_pending_catchup:
                    active_store.set_pending_catchup_from(provider_name, patient_id, None)

                active_token = (
                    refreshed["access_token"]
                    if refreshed is not None and refreshed.get("access_token")
                    else fresh_conn["access_token"]
                )
                last_data_dt = _parse_utc_iso(fresh_conn.get("last_data_at") or conn.get("last_data_at"))
                threshold = timedelta(minutes=runtime_settings.periodic_sync_gap_fill_threshold_minutes)
                gap_filled = False

                if result.get("records_published", 0) > 0:
                    if last_data_dt is not None and (effective_start - last_data_dt) > threshold:
                        gap_start = max(last_data_dt - overlap, min_allowed)
                        if gap_start < effective_start:
                            await provider.request_backfill(
                                patient_id=patient_id,
                                access_token=active_token,
                                start_time=gap_start,
                                end_time=effective_start,
                                chunk_days=provider.backfill_chunk_days,
                                delay_seconds=runtime_settings.garmin_backfill_delay_seconds,
                                max_attempts=runtime_settings.garmin_sync_max_attempts,
                                publish_payload=_publish_one,
                            )
                            # Schedule one follow-up pass after a short indexing cooldown in case slow BLE streams (like 48h continuous HR) were still indexing when the device first woke up
                            active_store.set_pending_catchup_from(
                                provider_name,
                                patient_id,
                                gap_start,
                                not_before=effective_now + timedelta(minutes=10),
                            )
                            gap_filled = True
                    latest_ts = _parse_utc_iso(result.get("latest_data_at"))
                    if latest_ts is not None:
                        active_store.update_last_data_at(provider_name, patient_id, latest_ts)
                elif (
                    last_data_dt is not None
                    and threshold < (effective_now - last_data_dt) <= timedelta(hours=48)
                ):
                    # Device went quiet recently (<= 48h): once per gap_probe_interval, check only the unfilled gap (1 chunk max, avoids polling long-idle accounts)
                    probe_interval = timedelta(
                        minutes=runtime_settings.periodic_sync_gap_probe_interval_minutes
                    )
                    last_probed_dt = _parse_utc_iso(
                        fresh_conn.get("last_gap_probed_at") or conn.get("last_gap_probed_at")
                    )
                    if last_probed_dt is None or (effective_now - last_probed_dt) >= probe_interval:
                        gap_start = max(last_data_dt - overlap, min_allowed)
                        if gap_start < effective_start:
                            probe_result = await provider.request_backfill(
                                patient_id=patient_id,
                                access_token=active_token,
                                start_time=gap_start,
                                end_time=effective_start,
                                chunk_days=provider.backfill_chunk_days,
                                delay_seconds=runtime_settings.garmin_backfill_delay_seconds,
                                max_attempts=runtime_settings.garmin_sync_max_attempts,
                                publish_payload=_publish_one,
                            )
                            if probe_result.get("records_published", 0) > 0:
                                probe_ts = _parse_utc_iso(probe_result.get("latest_data_at"))
                                if probe_ts is not None:
                                    active_store.update_last_data_at(provider_name, patient_id, probe_ts)
                                active_store.set_pending_catchup_from(
                                    provider_name,
                                    patient_id,
                                    gap_start,
                                    not_before=effective_now + timedelta(minutes=10),
                                )
                            gap_filled = True
                        active_store.update_last_gap_probed_at(provider_name, patient_id, effective_now)

                reconcile_hours = runtime_settings.periodic_sync_reconcile_interval_hours
                if reconcile_hours > 0:
                    last_reconciled_dt = _parse_utc_iso(
                        fresh_conn.get("last_reconciled_at")
                        or conn.get("last_reconciled_at")
                    )
                    if last_reconciled_dt is None:
                        linked_dt = _parse_utc_iso(conn.get("linked_at"))
                        if linked_dt is not None:
                            # Deterministically stagger the first reconcile across the interval per patient so large deployments do not burst all reconciliations in the same cycle
                            stagger_span = max(1, int(reconcile_hours * 3600))
                            offset_sec = zlib.crc32(f"{provider_name}:{patient_id}".encode("utf-8")) % stagger_span
                            last_reconciled_dt = linked_dt - timedelta(seconds=offset_sec)
                    if last_reconciled_dt is None or (effective_now - last_reconciled_dt) >= timedelta(hours=reconcile_hours):
                        reconcile_cap = effective_now - timedelta(days=runtime_settings.periodic_sync_reconcile_lookback_days)
                        # Always reconcile at least the last 48h (and further back if last_data_dt is older)
                        min_reconcile_window = effective_now - timedelta(hours=48)
                        candidate_start = (
                            min(last_data_dt - overlap, min_reconcile_window)
                            if last_data_dt is not None
                            else reconcile_cap
                        )
                        reconcile_start = max(candidate_start, reconcile_cap, min_allowed)
                        if not gap_filled and reconcile_start < effective_start:
                            reconcile_result = await provider.request_backfill(
                                patient_id=patient_id,
                                access_token=active_token,
                                start_time=reconcile_start,
                                end_time=effective_start,
                                chunk_days=provider.backfill_chunk_days,
                                delay_seconds=runtime_settings.garmin_backfill_delay_seconds,
                                max_attempts=runtime_settings.garmin_sync_max_attempts,
                                publish_payload=_publish_one,
                            )
                            if reconcile_result.get("records_published", 0) > 0:
                                rec_ts = _parse_utc_iso(reconcile_result.get("latest_data_at"))
                                if rec_ts is not None:
                                    active_store.update_last_data_at(provider_name, patient_id, rec_ts)
                                if last_data_dt is None or (effective_start - last_data_dt) > threshold:
                                    active_store.set_pending_catchup_from(
                                        provider_name,
                                        patient_id,
                                        reconcile_start,
                                        not_before=effective_now + timedelta(minutes=10),
                                    )
                        active_store.update_last_reconciled_at(provider_name, patient_id, effective_now)

                synced += 1
            elif result.get("status") == "skipped":
                skipped += 1
            else:
                failed += 1
        except Exception as exc:
            logger.warning("Periodic sync failed for %s/%s: %s", provider_name, patient_id, exc)
            failed += 1

    return {"synced": synced, "skipped": skipped, "failed": failed}


class _PeriodicSyncWorker:
    """Background worker that periodically polls REST providers and recovers downtime windows"""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._last_oura_renew_at: Optional[datetime] = None

    def start(self) -> None:
        if not get_settings().periodic_sync_enabled:
            return
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="periodic-sync-worker")

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        assert self._stop_event is not None
        settings = get_settings()
        delay = settings.periodic_sync_startup_delay_seconds
        if delay > 0:
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                return
            except asyncio.TimeoutError:
                pass

        while not self._stop_event.is_set():
            try:
                stats = await run_periodic_sync_once()
                if stats["synced"] or stats["failed"]:
                    logger.info("Periodic REST sync cycle complete: %s", stats)
            except Exception as exc:
                logger.warning("Periodic REST sync cycle error: %s", exc)

            now_utc = datetime.now(timezone.utc)
            if self._last_oura_renew_at is None or (now_utc - self._last_oura_renew_at) >= timedelta(hours=24):
                try:
                    oura_provider = get_provider("oura")
                    renew_fn = getattr(oura_provider, "renew_expiring_webhook_subscriptions", None)
                    if callable(renew_fn):
                        await renew_fn()
                    self._last_oura_renew_at = now_utc
                except Exception as exc:
                    logger.warning("Oura webhook auto-renewal check failed: %s", exc)

            interval = get_settings().periodic_sync_interval_seconds
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue


periodic_sync_worker = _PeriodicSyncWorker()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    start_internal_server()
    outbox_worker.start()
    periodic_sync_worker.start()
    polar_worker = asyncio.create_task(run_polar_worker())
    try:
        yield
    finally:
        polar_worker.cancel()
        with suppress(asyncio.CancelledError):
            await polar_worker
        await periodic_sync_worker.stop()
        await outbox_worker.stop()


app = FastAPI(
    title="Wearables Cloud Connector Service",
    description="Modular multi-provider cloud telemetry connector for the Wearables platform",
    version=_get_service_version(),
    root_path=_root_path,
    docs_url="/docs" if _enable_docs else None,
    redoc_url="/redoc" if _enable_docs else None,
    lifespan=_lifespan,
)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": "wearables-cloud-connector",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/providers")
async def get_providers():
    providers = list_available_providers()
    settings = get_settings()
    capabilities = {}
    for name in providers:
        provider = get_provider(name)
        connection_enabled = provider.is_connection_available(settings)
        backfill_enabled = connection_enabled and provider.is_backfill_enabled()
        capabilities[name] = {
            "supports_historical_backfill": provider.supports_historical_backfill,
            "backfill_enabled": backfill_enabled,
            "backfill_mode": provider.backfill_mode,
            "max_backfill_days": provider.max_backfill_days,
            "backfill_day_options": provider.get_backfill_day_options(),
            "pre_auth_history_allowed": provider.is_pre_auth_history_allowed(),
            "requires_historical_permission": provider.requires_historical_permission,
            "connection_enabled": connection_enabled,
        }
    return {
        "available_providers": providers,
        "capabilities": capabilities,
    }


def _require_cloud_connection(provider_name: str) -> None:
    provider = get_provider(provider_name)
    if not provider.is_connection_available(get_settings()):
        raise HTTPException(
            503,
            f"{provider_name.capitalize()} cloud sync is unavailable until its credentials are configured.",
        )


def _create_oauth_session(
    *,
    provider_name: str,
    patient_id: str,
    redirect_uri: Optional[str],
    return_url: Optional[str],
    allow_pre_auth: bool = False,
    store: ConnectionStore,
    device_timezone: Optional[str] = None,
) -> dict:
    """Generates PKCE pair, stores pending state, and builds the provider authorization URL"""
    try:
        provider = get_provider(provider_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    provider_name = provider_name.lower()
    _require_cloud_connection(provider_name)
    if provider_name == "polar":
        device_timezone = device_timezone or get_settings().polar_device_timezone
        try:
            ZoneInfo(device_timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise HTTPException(422, "Invalid Polar device time zone")
        if redirect_uri and redirect_uri != get_settings().oauth_redirect_uri:
            raise HTTPException(400, "Use the registered Polar callback")
        if return_url not in (None, "wearables://oauth-callback"):
            raise HTTPException(400, "Unknown app return URL")
    try:
        code_verifier, code_challenge = provider.generate_pkce_pair()
        state = secrets.token_urlsafe(32)
        effective_redirect = redirect_uri or get_settings().oauth_redirect_uri
        auth_url = provider.build_authorization_url(
            state=state,
            code_challenge=code_challenge,
            redirect_uri=effective_redirect,
        )
    except ValueError as e:
        raise HTTPException(status_code=503 if provider_name == "polar" else 500, detail=str(e))
    except NotImplementedError as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        store.save_pending_state(
            state=state,
            provider=provider_name,
            patient_id=patient_id,
            code_verifier=code_verifier,
            redirect_uri=effective_redirect,
            return_url=return_url,
            device_timezone=device_timezone,
            allow_pre_auth=allow_pre_auth,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    return {
        "provider": provider_name,
        "patient_id": patient_id,
        "state": state,
        "authorization_url": auth_url,
    }


@app.post("/auth/{provider_name}/login")
async def init_oauth_login(
    provider_name: str,
    request: Optional[OAuthInitRequest] = Body(default=None),
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """Step 1 of OAuth 2.0 PKCE: validates the case JWT and returns the authorization URL"""
    patient_id = extract_patient_id(claims)
    return _create_oauth_session(
        provider_name=provider_name,
        patient_id=patient_id,
        redirect_uri=request.redirect_uri if request else None,
        return_url=request.return_url if request else None,
        device_timezone=request.device_timezone if request else None,
        allow_pre_auth=request.allow_pre_auth if request else False,
        store=store,
    )


@app.get("/auth/{provider_name}/login")
async def start_oauth_login(
    provider_name: str,
    patient_id: Optional[str] = Query(None, description="Patient UUID in the Wearables platform"),
    redirect: bool = Query(True, description="Redirect browser directly to the provider consent page"),
    redirect_uri: Optional[str] = Query(None, description="Optional override for OAuth redirect_uri"),
    return_url: Optional[str] = Query(None, description="Optional URL to redirect the user to after linking"),
    allow_pre_auth: bool = Query(
        False,
        description="Explicit patient option allowing pre-auth historical backfill when enabled",
    ),
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """GET variant of OAuth login initiation; requires a valid case JWT matching patient_id"""
    token_patient_id = extract_patient_id(claims)
    if patient_id is not None:
        assert_patient_matches(claims, patient_id)
        effective_patient_id = patient_id
    else:
        effective_patient_id = token_patient_id

    session = _create_oauth_session(
        provider_name=provider_name,
        patient_id=effective_patient_id,
        redirect_uri=redirect_uri,
        return_url=return_url,
        allow_pre_auth=allow_pre_auth,
        store=store,
    )

    if redirect:
        return RedirectResponse(url=session["authorization_url"], status_code=302)

    return session


def _render_connected_html(provider_name: str, permissions: list[str]) -> str:
    provider_label = provider_name.capitalize()
    sharing = "Health and activity data will now synchronize automatically."
    perms_badges = "".join(
        f'<span style="display:inline-block;background:#e0f2fe;color:#0369a1;padding:4px 10px;'
        f'border-radius:999px;font-size:12px;font-weight:600;margin:2px;">{p}</span>'
        for p in permissions
    ) or '<span style="color:#64748b;font-size:13px;">Standard access</span>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Wearables – {provider_label} Connected</title>
</head>
<body style="margin:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#f8fafc;color:#0f172a;display:flex;align-items:center;justify-content:center;min-height:100vh;">
  <div style="background:#ffffff;max-width:440px;width:90%;padding:36px 32px;border-radius:16px;box-shadow:0 10px 25px rgba(15,23,42,0.08);text-align:center;">
    <div style="width:56px;height:56px;border-radius:50%;background:#dcfce7;color:#15803d;display:inline-flex;align-items:center;justify-content:center;font-size:28px;margin-bottom:16px;">&#10003;</div>
    <h1 style="font-size:22px;margin:0 0 8px;">{provider_label} Account Connected</h1>
    <p style="font-size:14px;color:#475569;line-height:1.5;margin:0 0 20px;">
      Your {provider_label} account has been linked to the <strong>Wearables</strong> platform. {sharing}
    </p>
    <div style="margin-bottom:24px;">
      <div style="font-size:12px;color:#64748b;margin-bottom:6px;text-transform:uppercase;letter-spacing:0.05em;">Active Permissions</div>
      {perms_badges}
    </div>
    <a href="wearables://oauth-callback?provider={provider_name}" onclick="if(window.opener){{window.close();return false;}}" style="display:inline-block;background:#0a4c9a;color:#ffffff;text-decoration:none;padding:12px 28px;border-radius:8px;font-size:15px;font-weight:600;">Return to Wearables App</a>
  </div>
  <script>
    setTimeout(function() {{
      window.location.href = "wearables://oauth-callback?provider={provider_name}";
    }}, 1000);
  </script>
</body>
</html>"""


async def _handle_oauth_callback(
    code: str,
    state: str,
    store: ConnectionStore,
    provider_override: Optional[str] = None,
    response_format: Optional[str] = None,
):
    pending = store.pop_pending_state(state)
    if not pending:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state parameter")

    provider_name = pending["provider"].lower()
    _require_cloud_connection(provider_name)
    if provider_override and provider_override.lower() != provider_name:
        raise HTTPException(400, "OAuth provider mismatch")
    if provider_name == "polar" and (datetime.now(timezone.utc) - datetime.fromisoformat(pending["created_at"])).total_seconds() > 600:
        raise HTTPException(400, "Polar login expired")
    patient_id = pending["patient_id"]
    code_verifier = pending["code_verifier"]
    redirect_uri = pending.get("redirect_uri")
    return_url = pending.get("return_url")

    if provider_name == "polar":
        try:
            store.begin_polar_exchange(patient_id, pending.get("source_selection"))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    try:
        try:
            provider = get_provider(provider_name)
            token_data = await provider.exchange_code_for_token(
                code=code,
                code_verifier=code_verifier,
                redirect_uri=redirect_uri,
            )
        except Exception as e:
            logger.error("OAuth token exchange failed for %s: %s", provider_name, e, exc_info=True)
            raise HTTPException(status_code=502, detail=f"OAuth token exchange failed: {e}")

        access_token = token_data.get("access_token", "")
        refresh_token = token_data.get("refresh_token")
        expires_in = token_data.get("expires_in")
        refresh_expires_in = token_data.get("refresh_token_expires_in")
        scope = token_data.get("scope", "")

        if provider_name == "polar":
            provider_user_id = str(token_data["x_user_id"])
            permissions = ["accesslink.read_all"]
        else:
            user_info = await provider.fetch_user_info(access_token)
            provider_user_id = (
                user_info.get("provider_user_id")
                or user_info.get("userId")
                or token_data.get("userId")
                or patient_id
            )
            permissions = user_info.get("permissions", [])

        try:
            conn = store.save_connection(
                provider=provider_name,
                patient_id=patient_id,
                provider_user_id=provider_user_id,
                device_timezone=pending.get("device_timezone"),
                oauth_selection=pending.get("source_selection"),
                access_token=access_token,
                refresh_token=refresh_token,
                expires_in=expires_in,
                refresh_token_expires_in=refresh_expires_in,
                scope=scope,
                permissions=permissions,
                allow_pre_auth_history=bool(pending.get("allow_pre_auth", False)),
            )

        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    finally:
        if provider_name == "polar":
            store.end_polar_exchange(patient_id)

    logger.info(
        "Linked patient_id='%s' to %s userId='%s' (permissions=%s)",
        patient_id,
        provider_name,
        provider_user_id,
        permissions,
    )

    if response_format == "json":
        return {
            "status": "connected",
            "provider": provider_name,
            "patient_id": patient_id,
            "provider_user_id": provider_user_id,
            "permissions": permissions,
            "scope": scope,
            "allow_pre_auth_history": conn.get("allow_pre_auth_history", False),
            "linked_at": conn["linked_at"],
        }

    if return_url:
        return RedirectResponse(url=return_url, status_code=302)

    return HTMLResponse(content=_render_connected_html(provider_name, permissions))


@app.get("/callback")
async def oauth_callback_root(
    code: str = Query(...),
    state: str = Query(...),
    format: Optional[str] = Query(None, description="Set to 'json' for raw JSON output"),
    store: ConnectionStore = Depends(get_store),
):
    """Step 2 of OAuth 2.0 PKCE"""
    return await _handle_oauth_callback(
        code=code, state=state, store=store, response_format=format
    )


@app.get("/auth/{provider_name}/callback")
async def oauth_callback_provider(
    provider_name: str,
    code: str = Query(...),
    state: str = Query(...),
    format: Optional[str] = Query(None, description="Set to 'json' for raw JSON output"),
    store: ConnectionStore = Depends(get_store),
):
    """Step 2 of OAuth 2.0 PKCE (provider-scoped callback route)"""
    return await _handle_oauth_callback(
        code=code,
        state=state,
        store=store,
        provider_override=provider_name,
        response_format=format,
    )


@app.get("/polar/source")
@app.put("/polar/source")
@app.delete("/polar/source")
async def polar_source(request: Request, response: Response, selection_id: Optional[str] = Query(None),
                       store: ConnectionStore = Depends(get_store),
                       claims: dict = Depends(verify_case_verification_token)):
    patient_id = extract_patient_id(claims)
    response.headers["Cache-Control"] = "no-store"
    if request.method == "GET":
        return store.polar_source(patient_id)
    if request.method == "DELETE" and not selection_id:
        raise HTTPException(422, "The current selection ID is required")
    try:
        return store.change_polar_bluetooth(
            patient_id, release_id=selection_id if request.method == "DELETE" else None,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/connections")
async def list_connections(
    provider: Optional[str] = Query(None),
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """Lists linked cloud provider accounts and sync preferences for the authenticated patient only"""
    patient_id = extract_patient_id(claims)
    return {
        "connections": store.list_connections(provider=provider, patient_id=patient_id),
        "preferences": store.get_patient_preferences(patient_id),
    }


@app.put("/connections/preferences")
async def update_sync_preferences(
    body: SyncPreferencesRequest,
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """Stores user sync mode preference (Health Connect/Apple Health vs. Cloud only)"""
    patient_id = extract_patient_id(claims)
    prefs = store.set_local_health_sync_enabled(patient_id, body.local_health_sync_enabled)
    return {
        "status": "updated",
        "patient_id": patient_id,
        "preferences": prefs,
    }


@app.post("/connections/{provider_name}/{patient_id}/refresh")
async def refresh_connection_token(
    provider_name: str,
    patient_id: str,
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """Refreshes an OAuth 2.0 access token using the stored refresh_token"""
    assert_patient_matches(claims, patient_id)
    _require_cloud_connection(provider_name)
    conn = store.get_connection(provider_name, patient_id)
    if not conn or not conn.get("refresh_token"):
        raise HTTPException(
            status_code=404,
            detail=f"No refreshable connection found for patient '{patient_id}' on '{provider_name}'",
        )

    try:
        provider = get_provider(provider_name)
        token_data = await provider.refresh_access_token(conn["refresh_token"])
    except Exception as e:
        if _is_permanent_auth_error(e):
            store.mark_auth_failed(provider_name, patient_id, str(e))
        raise HTTPException(status_code=502, detail=f"Token refresh failed: {e}")

    updated = store.save_connection(
        provider=provider_name,
        patient_id=patient_id,
        provider_user_id=conn["provider_user_id"],
        access_token=token_data["access_token"],
        refresh_token=token_data.get("refresh_token", conn["refresh_token"]),
        expires_in=token_data.get("expires_in"),
        refresh_token_expires_in=token_data.get("refresh_token_expires_in"),
        scope=token_data.get("scope"),
    )
    return {
        "status": "refreshed",
        "provider": provider_name,
        "patient_id": patient_id,
        "expires_at": updated["expires_at"],
    }


def _is_permanent_auth_error(exc: Exception) -> bool:
    """Returns True when an OAuth token refresh failed due to revoked/expired credentials (5xx)"""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        if exc.response.status_code in (400, 401, 403):
            return True
    msg = str(exc).lower()
    return any(
        needle in msg
        for needle in (
            "invalid_grant",
            "invalid_token",
            "revoked",
            "expired",
            "http 400",
            "http 401",
            "unauthorized",
        )
    )


async def _ensure_fresh_connection(
    provider,
    store: ConnectionStore,
    provider_name: str,
    patient_id: str,
    conn: Dict[str, Any],
    *,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Refreshes stored OAuth access token if expired (or forced)"""
    now_ts = int(datetime.now(timezone.utc).timestamp())
    expired = bool(conn.get("expires_at") and now_ts >= conn["expires_at"])
    if (force_refresh or expired) and conn.get("refresh_token"):
        try:
            refreshed = await provider.refresh_access_token(conn["refresh_token"])
            return store.save_connection(
                provider=provider_name,
                patient_id=patient_id,
                provider_user_id=conn["provider_user_id"],
                access_token=refreshed["access_token"],
                refresh_token=refreshed.get("refresh_token", conn["refresh_token"]),
                expires_in=refreshed.get("expires_in"),
                refresh_token_expires_in=refreshed.get("refresh_token_expires_in"),
                scope=refreshed.get("scope"),
            )
        except Exception as exc:
            logger.warning("Auto-refresh failed for patient %s: %s", patient_id, exc)
            if _is_permanent_auth_error(exc):
                marked = store.mark_auth_failed(provider_name, patient_id, str(exc))
                if marked:
                    return marked
    return conn


def _check_polar_link(store, patient_id, connection):
    if connection.get("disconnecting") or store.get_connection("polar", patient_id) is not connection:
        raise HTTPException(409, "Polar account changed during sync")


def _to_utc_datetime(value: Optional[datetime], default: datetime) -> datetime:
    dt = value or default
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@app.put("/connections/{provider_name}/{patient_id}/pre-auth")
async def update_pre_auth_consent(
    provider_name: str,
    patient_id: str,
    body: PreAuthConsentRequest,
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """Updates patient consent for requesting historical data recorded prior to account linking"""
    assert_patient_matches(claims, patient_id)
    updated = store.set_pre_auth_history(provider_name, patient_id, body.allow_pre_auth_history)
    if not updated:
        raise HTTPException(status_code=404, detail="Connection not found")
    return {
        "status": "updated",
        "provider": provider_name,
        "patient_id": patient_id,
        "allow_pre_auth_history": updated["allow_pre_auth_history"],
    }


@app.delete("/connections/{provider_name}/{patient_id}")
async def delete_connection(
    provider_name: str,
    patient_id: str,
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """Deregisters the user at the provider and deletes the local patient link"""
    assert_patient_matches(claims, patient_id)
    conn = store.get_connection(provider_name, patient_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")

    if provider_name.lower() == "polar":
        store.pause_polar_link(patient_id)
        try:
            if str(conn["provider_user_id"]).isdecimal():
                await get_provider("polar").deregister_link(conn)
        except Exception as exc:
            raise HTTPException(502, "Local Polar sharing stopped. Retry disconnect to remove the Polar registration.") from exc
        if store.get_connection("polar", patient_id) is conn:
            store.delete_connection("polar", patient_id)
        return {"status": "disconnected", "provider": "polar", "patient_id": patient_id}

    try:
        provider = get_provider(provider_name)
        conn = await _ensure_fresh_connection(provider, store, provider_name, patient_id, conn)
        if conn.get("access_token"):
            await provider.deregister_user(conn["access_token"])
    except Exception as e:
        logger.warning("Provider deregistration returned warning for %s: %s", patient_id, e)

    store.delete_connection(provider_name, patient_id)
    return {
        "status": "disconnected",
        "provider": provider_name,
        "patient_id": patient_id,
    }


@app.post("/sync/{provider_name}", response_model=SyncResponse)
async def sync_provider(
    provider_name: str,
    request: SyncRequest,
    publisher: CloudKafkaPublisher = Depends(get_publisher),
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    assert_patient_matches(claims, request.patient_id)
    _require_cloud_connection(provider_name)
    try:
        provider = get_provider(provider_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    credentials = dict(request.credentials or {})
    polar_connection = None
    if provider_name.lower() == "polar":
        if credentials:
            raise HTTPException(400, "Polar sync uses the linked account")
        polar_connection = store.get_connection("polar", request.patient_id)
        if not polar_connection or polar_connection.get("disconnecting"):
            raise HTTPException(404, "Connect Polar Flow first")
        if polar_connection["expires_at"] <= datetime.now(timezone.utc).timestamp():
            raise HTTPException(409, "Reconnect the expired Polar account")
        credentials["token"] = polar_connection["access_token"]
        provider.set_device_timezone(polar_connection.get("device_timezone"))

    # If no explicit token was passed in the request, look up patient's linked OAuth account (maybe remove)
    if not credentials.get("token") and not credentials.get("personal_token") and not credentials.get("mock_data"):
        conn = store.get_connection(provider_name, request.patient_id)
        if conn:
            conn = await _ensure_fresh_connection(
                provider, store, provider_name, request.patient_id, conn
            )
            credentials["token"] = conn.get("access_token", "")

    is_valid = await provider.validate_credentials(credentials)
    if not is_valid:
        raise HTTPException(
            status_code=401,
            detail=f"Invalid or missing credentials for provider '{provider_name}'. Connect the user via /auth/{provider_name}/login first.",
        )

    try:
        requested_date = request.requested_date
        if requested_date is not None:
            if not polar_connection or request.start_time or request.end_time:
                raise ValueError("A calendar day sync requires a linked account and no separate time range")
            payload = await provider.fetch_day(polar_connection, requested_date)
        else:
            payload = await provider.fetch_telemetry(
                patient_id=request.patient_id,
                credentials=credentials,
                start_time=request.start_time,
                end_time=request.end_time,
            )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if polar_connection and status in (401, 403):
            raise HTTPException(409, "Check Polar Flow authorization and reconnect the account") from exc
        if status == 429:
            raise HTTPException(429, "Provider request limit reached. Retry later.") from exc
        raise HTTPException(502, "Provider could not supply the requested readings") from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid sync interval or provider measurement") from exc
    except Exception as e:
        logger.error("Error fetching telemetry from %s: %s", provider_name, e, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Failed to fetch data from {provider_name}: {e}")

    if polar_connection is not None:
        _check_polar_link(store, request.patient_id, polar_connection)
        empty = not any((payload.measurements.instantaneous, payload.measurements.cumulative, payload.measurements.duration))
        published = False if empty else publish_readings(payload, publisher)
        if not empty and not published:
            raise HTTPException(503, "Kafka did not confirm delivery")
    else:
        published = publisher.publish_payload(payload.model_dump(mode="json"))
    if published and polar_connection is None:
        now_synced = _to_utc_datetime(request.end_time, datetime.now(timezone.utc))
        store.update_last_synced_at(provider_name, request.patient_id, now_synced)
        latest_ts = payload_latest_timestamp(payload)
        if latest_ts is not None:
            store.update_last_data_at(provider_name, request.patient_id, latest_ts)

    return SyncResponse(
        provider=provider_name,
        patient_id=request.patient_id,
        status="success",
        instantaneous_count=len(payload.measurements.instantaneous),
        cumulative_count=len(payload.measurements.cumulative),
        duration_count=len(payload.measurements.duration),
        waveform_count=len(payload.measurements.waveforms),
        published_to_kafka=published,
        timestamp=datetime.now(timezone.utc),
    )


@app.post("/sync/{provider_name}/history", response_model=HistoryBackfillResponse)
async def sync_provider_history(
    provider_name: str,
    request: HistoryBackfillRequest,
    publisher: CloudKafkaPublisher = Depends(get_publisher),
    outbox: OutboxQueue = Depends(get_outbox),
    store: ConnectionStore = Depends(get_store),
    claims: dict = Depends(verify_case_verification_token),
):
    """Triggers historical backfill (webhook or REST pull) with provider limits, pre-auth & loop guards"""
    assert_patient_matches(claims, request.patient_id)
    _require_cloud_connection(provider_name)
    try:
        provider = get_provider(provider_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not provider.supports_historical_backfill:
        raise HTTPException(
            status_code=501,
            detail=f"Historical backfill is not implemented for '{provider_name}'",
        )

    runtime_settings = get_settings()
    if not provider.is_backfill_enabled():
        raise HTTPException(
            status_code=503,
            detail=f"Historical backfill is disabled for '{provider_name}' (requires production/enterprise access and backfill enabled)",
        )

    conn = store.get_connection(provider_name, request.patient_id)
    if not conn or not conn.get("access_token"):
        raise HTTPException(
            status_code=404,
            detail=f"No linked connection found for patient '{request.patient_id}' on '{provider_name}'",
        )

    conn = await _ensure_fresh_connection(
        provider, store, provider_name, request.patient_id, conn
    )

    is_polar = provider_name.lower() == "polar"
    if is_polar:
        _check_polar_link(store, request.patient_id, conn)
        if conn["expires_at"] <= datetime.now(timezone.utc).timestamp():
            raise HTTPException(409, "Reconnect the expired Polar account")
        provider.set_device_timezone(conn.get("device_timezone"))

    permissions = list(conn.get("permissions", []))
    if not provider.has_historical_permission(permissions):
        try:
            user_info = await provider.fetch_user_info(conn["access_token"])
            refreshed_perms = user_info.get("permissions", [])
            if refreshed_perms:
                permissions = refreshed_perms
                store.update_permissions(provider_name, conn["provider_user_id"], permissions)
        except Exception as exc:
            logger.warning("Failed to refresh permissions before backfill for %s: %s", request.patient_id, exc)

        if not provider.has_historical_permission(permissions):
            raise HTTPException(
                status_code=403,
                detail="Missing HISTORICAL_DATA_EXPORT permission from user consent",
            )

    now = datetime.now(timezone.utc)
    effective_end = _to_utc_datetime(request.end_time, now)
    max_days = max(1, int(provider.max_backfill_days))
    capped_days = min(request.days, max_days)
    requested_start = _to_utc_datetime(request.start_time, effective_end - timedelta(days=capped_days))
    requested_date = request.requested_date
    if requested_date is not None:
        if not is_polar or request.start_time or request.end_time:
            raise HTTPException(422, "A calendar day import cannot be combined with a time range")
        today = now.astimezone(provider.zone).date()
        if not today - timedelta(days=max_days - 1) <= requested_date <= today:
            raise HTTPException(422, "Selected date is outside the supported history window")
        requested_start = datetime.combine(requested_date, time.min, provider.zone).astimezone(timezone.utc)
        next_day = datetime.combine(requested_date + timedelta(days=1), time.min, provider.zone)
        effective_end = min(now, next_day.astimezone(timezone.utc))
    earliest_allowed = effective_end - timedelta(days=max_days)
    if requested_start < earliest_allowed:
        requested_start = earliest_allowed

    pre_auth_allowed = (
        provider.is_pre_auth_history_allowed()
        and request.allow_pre_auth
        and bool(conn.get("allow_pre_auth_history", False))
    )

    effective_start = requested_start
    if not pre_auth_allowed and conn.get("linked_at"):
        try:
            linked_at = _to_utc_datetime(datetime.fromisoformat(conn["linked_at"]), requested_start)
            if effective_start < linked_at:
                effective_start = linked_at
        except ValueError:
            pass

    if effective_start >= effective_end:
        return HistoryBackfillResponse(
            provider=provider_name,
            patient_id=request.patient_id,
            status="skipped",
            start_time=effective_start,
            end_time=effective_end,
            pre_auth_applied=pre_auth_allowed,
            skipped={
                "window": "Requested range precedes account link time and pre-auth history is not enabled"
            },
        )

    max_attempts = runtime_settings.garmin_sync_max_attempts
    chunk_days = (
        runtime_settings.garmin_backfill_chunk_days
        if provider.backfill_mode == "webhook"
        else provider.backfill_chunk_days
    )

    async def _publish_one(payload) -> bool:
        if is_polar:
            _check_polar_link(store, request.patient_id, conn)
        return await _publish_or_enqueue_payload(payload, publisher, outbox)

    async def _run_backfill(token: str) -> Dict[str, Any]:
        return await provider.request_backfill(
            patient_id=request.patient_id,
            access_token=token,
            start_time=effective_start,
            end_time=effective_end,
            data_types=request.data_types,
            chunk_days=chunk_days,
            delay_seconds=runtime_settings.garmin_backfill_delay_seconds,
            max_attempts=max_attempts,
            should_skip_window=lambda k: store.should_skip_sync_window(k, max_attempts=max_attempts),
            record_window=store.record_sync_window,
            publish_payload=_publish_one,
        )

    result = await _run_backfill(conn["access_token"])

    if result.get("auth_failed") and conn.get("refresh_token"):
        refreshed_conn = await _ensure_fresh_connection(
            provider, store, provider_name, request.patient_id, conn, force_refresh=True
        )
        if refreshed_conn.get("access_token") != conn.get("access_token"):
            result = await _run_backfill(refreshed_conn["access_token"])

    if is_polar:
        _check_polar_link(store, request.patient_id, conn)
    elif result.get("status") in ("synced", "triggered"):
        store.update_last_synced_at(provider_name, request.patient_id, effective_end)

    return HistoryBackfillResponse(
        provider=provider_name,
        patient_id=request.patient_id,
        status=result["status"],
        start_time=effective_start,
        end_time=effective_end,
        pre_auth_applied=pre_auth_allowed,
        triggered=result.get("triggered", []),
        already_requested=result.get("already_requested", []),
        skipped=result.get("skipped", {}),
        failed=result.get("failed", {}),
        records_accepted=result.get("records_published"),
    )


def _publish_fast_path_sync(publisher: CloudKafkaPublisher, payload_dicts: list[dict], timeout: float) -> int:
    if hasattr(publisher, "publish_batch"):
        try:
            return publisher.publish_batch(
                payload_dicts, flush_timeout=timeout, max_connect_retries=1
            )
        except TypeError:
            return publisher.publish_batch(payload_dicts, flush_timeout=timeout)
    published = 0
    for payload_dict in payload_dicts:
        if publisher.publish_payload(payload_dict, flush_timeout=timeout):
            published += 1
        else:
            break
    return published


def _parse_webhook_body(raw_body: bytes) -> Any:
    """Parses JSON webhook request body (dict, list, or {} if empty)"""
    if not raw_body or not raw_body.strip():
        return {}
    try:
        parsed = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid webhook JSON payload: {exc}") from exc
    if not isinstance(parsed, (dict, list)):
        raise HTTPException(status_code=400, detail="Webhook payload must be a JSON object or array")
    return parsed


def _resolve_connection_across_aliases(
    store: ConnectionStore,
    provider_name: str,
    provider_user_id: str,
) -> Optional[Dict[str, Any]]:
    for alias in get_provider_aliases(provider_name):
        conn = store.get_connection_by_provider_user_id(alias, provider_user_id)
        if conn:
            return conn
    return None


def _resolve_patient_across_aliases(
    store: ConnectionStore,
    provider_name: str,
    provider_user_id: str,
) -> Optional[str]:
    conn = _resolve_connection_across_aliases(store, provider_name, provider_user_id)
    return conn.get("patient_id") if conn else None


async def _process_webhook_pull_targets(
    *,
    provider_name: str,
    provider,
    targets: List[WebhookPullTarget],
    publisher: CloudKafkaPublisher,
    outbox: OutboxQueue,
    store: ConnectionStore,
) -> None:
    """Executes targeted REST pulls triggered by notify-only webhook pings."""
    now = datetime.now(timezone.utc)
    for target in targets:
        if target.operation.upper() == "DELETE":
            continue
        conn = _resolve_connection_across_aliases(store, provider_name, target.provider_user_id)
        if not conn or not conn.get("access_token"):
            logger.warning(
                "Skipping notify-only webhook for %s userId='%s': no linked connection",
                provider_name,
                target.provider_user_id,
            )
            continue

        stored_provider = (conn.get("provider") or provider_name).lower()
        patient_id = conn["patient_id"]
        effective_end = _to_utc_datetime(target.end_time, now) if target.end_time else now
        if target.start_time is not None:
            effective_start = _to_utc_datetime(target.start_time, effective_end - timedelta(hours=1))
        else:
            last_data_dt = _parse_utc_iso(conn.get("last_data_at"))
            if last_data_dt is not None:
                overlap = timedelta(minutes=get_settings().periodic_sync_overlap_minutes)
                min_allowed = effective_end - timedelta(days=max(1, int(provider.max_backfill_days)))
                effective_start = max(last_data_dt - overlap, min_allowed)
            else:
                effective_start = effective_end - timedelta(hours=24)
        if effective_start >= effective_end:
            effective_start = effective_end - timedelta(minutes=15)

        scoped_target = WebhookPullTarget(
            provider_user_id=target.provider_user_id,
            start_time=effective_start,
            end_time=effective_end,
            data_types=target.data_types,
            operation=target.operation,
        )

        try:
            fresh_conn = await _ensure_fresh_connection(
                provider, store, stored_provider, patient_id, conn
            )
            credentials = {
                "token": fresh_conn["access_token"],
                "access_token": fresh_conn["access_token"],
            }
            try:
                payload = await provider.fetch_webhook_telemetry(
                    patient_id=patient_id,
                    credentials=credentials,
                    target=scoped_target,
                )
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response is not None else 0
                if status_code not in (401, 403) or not fresh_conn.get("refresh_token"):
                    raise
                refreshed = await _ensure_fresh_connection(
                    provider, store, stored_provider, patient_id, fresh_conn, force_refresh=True
                )
                if refreshed.get("access_token") == fresh_conn.get("access_token"):
                    raise
                payload = await provider.fetch_webhook_telemetry(
                    patient_id=patient_id,
                    credentials={
                        "token": refreshed["access_token"],
                        "access_token": refreshed["access_token"],
                    },
                    target=scoped_target,
                )

            count = _payload_measurement_count(payload)
            if count > 0:
                prev_last_data_dt = _parse_utc_iso(
                    fresh_conn.get("last_data_at") or conn.get("last_data_at")
                )
                threshold = timedelta(
                    minutes=get_settings().periodic_sync_gap_fill_threshold_minutes
                )
                # When a webhook wakes a connection after a >30m silence, schedule one follow-up catch-up after a 10m indexing cooldown
                if prev_last_data_dt is not None and (effective_end - prev_last_data_dt) > threshold:
                    store.set_pending_catchup_from(
                        stored_provider,
                        patient_id,
                        effective_start,
                        not_before=effective_end + timedelta(minutes=10),
                    )
                await _publish_or_enqueue_payload(payload, publisher, outbox)
                store.update_last_data_at(
                    stored_provider,
                    patient_id,
                    payload_latest_timestamp(payload) or effective_end,
                )
            store.update_last_synced_at(stored_provider, patient_id, effective_end)
            logger.info(
                "Processed notify-only webhook pull for %s patient='%s' dataTypes=%s (%d measurements)",
                provider_name,
                patient_id,
                scoped_target.data_types,
                count,
            )
        except Exception as exc:
            logger.warning(
                "Notify-only webhook pull failed for %s/%s: %s",
                provider_name,
                patient_id,
                exc,
            )


@app.get("/webhooks/{provider_name}")
async def provider_webhook_verify(
    provider_name: str,
    request: Request,
):
    """Handles GET endpoint verification challenges for webhook providers (if supported)"""
    try:
        provider = get_provider(provider_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        provider.verify_webhook_request(request.headers, b"")
        handshake = provider.handle_webhook_handshake(None, request.headers, request.query_params)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))

    if handshake is not None:
        return handshake
    raise HTTPException(status_code=400, detail=f"No GET webhook verification handler for '{provider_name}'")


@app.post("/webhooks/{provider_name}")
async def provider_webhook(
    provider_name: str,
    request: Request,
    background_tasks: BackgroundTasks,
    default_patient_id: Optional[str] = Query(
        None, description="Optional fallback patient_id if webhook items omit a linked userId"
    ),
    publisher: CloudKafkaPublisher = Depends(get_publisher),
    outbox: OutboxQueue = Depends(get_outbox),
    store: ConnectionStore = Depends(get_store),
):
    """Receives PUSH & notify-only webhooks: verifies signatures, handles verification handshakes, publishes pushes or queues REST pulls"""
    try:
        provider = get_provider(provider_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    raw_body = await request.body()
    try:
        provider.verify_webhook_request(request.headers, raw_body)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))

    payload_body = _parse_webhook_body(raw_body)
    if provider_name.lower() == "polar":
        polar_dict = payload_body if isinstance(payload_body, dict) else {}
        return accept_notification(raw_body, request.headers, polar_dict, store)

    handshake = provider.handle_webhook_handshake(payload_body, request.headers, request.query_params)
    if handshake is not None:
        return handshake

    #Handle deregistration notifications
    deregistered_count = 0
    permission_updates = 0
    if isinstance(payload_body, dict):
        deregistrations = payload_body.get("deregistrations", [])
        if isinstance(deregistrations, list):
            for item in deregistrations:
                uid = item.get("userId") if isinstance(item, dict) else None
                if uid:
                    for alias in get_provider_aliases(provider_name):
                        if store.delete_connection_by_provider_user_id(alias, uid):
                            deregistered_count += 1
                            logger.info("Processed deregistration webhook for %s userId='%s'", alias, uid)

        #  Handle user permission change notifications
        perm_changes = payload_body.get("userPermissionsChange", [])
        if isinstance(perm_changes, list):
            for item in perm_changes:
                if isinstance(item, dict) and item.get("userId"):
                    uid = item["userId"]
                    perms = item.get("permissions", [])
                    for alias in get_provider_aliases(provider_name):
                        if store.update_permissions(alias, uid, perms):
                            permission_updates += 1
                            logger.info("Updated permissions for %s userId='%s': %s", alias, uid, perms)

    # Parse health & activity push summaries and persist before returning 200 OK
    payloads = provider.parse_webhook_payload(
        data=payload_body,
        resolve_patient_id=lambda uid: _resolve_patient_across_aliases(store, provider_name, uid),
        default_patient_id=default_patient_id,
    )

    payload_dicts = [payload.model_dump(mode="json") for payload in payloads]
    total_measurements = sum(
        len(payload.measurements.instantaneous)
        + len(payload.measurements.cumulative)
        + len(payload.measurements.duration)
        + len(payload.measurements.waveforms)
        for payload in payloads
    )

    published_batches = 0
    queued_batches = 0
    if payload_dicts:
        pending = payload_dicts
        if not await asyncio.to_thread(outbox.has_pending):
            fast_timeout = get_settings().kafka_webhook_fast_timeout
            published_batches = await asyncio.to_thread(
                _publish_fast_path_sync, publisher, payload_dicts, fast_timeout
            )
            pending = payload_dicts[published_batches:]

        if pending:
            try:
                queued_batches = await asyncio.to_thread(outbox.enqueue, pending)
            except (OutboxFullError, OSError) as exc:
                logger.error("Webhook outbox enqueue failed for '%s': %s", provider_name, exc)
                raise HTTPException(
                    status_code=503,
                    detail="Webhook outbox storage unavailable; retry later",
                )
            outbox_worker.notify()

    # Schedule REST pulls for notify-only webhook pings
    pull_targets = provider.extract_webhook_pull_targets(payload_body)
    if pull_targets:
        background_tasks.add_task(
            _process_webhook_pull_targets,
            provider_name=provider_name,
            provider=provider,
            targets=pull_targets,
            publisher=publisher,
            outbox=outbox,
            store=store,
        )

    payload_keys = list(payload_body.keys()) if isinstance(payload_body, dict) else f"list[{len(payload_body)}]"
    logger.info(
        "Processed webhook from '%s' (keys=%s): %d published directly, %d queued in outbox (%d measurements), %d notify-only pulls queued",
        provider_name,
        payload_keys,
        published_batches,
        queued_batches,
        total_measurements,
        len(pull_targets),
    )
    return {
        "status": "accepted",
        "provider": provider_name,
        "published_batches": published_batches,
        "queued_batches": queued_batches,
        "total_measurements": total_measurements,
        "queued_pull_targets": len(pull_targets),
        "deregistered_users": deregistered_count,
        "permission_updates": permission_updates,
        "received_at": datetime.now(timezone.utc).isoformat(),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
