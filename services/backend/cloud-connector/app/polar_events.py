"""Receive signed AccessLink notifications and deliver from the existing persistent store."""

import asyncio
import hashlib
import hmac
import logging
import re
from datetime import date, datetime

import httpx
from fastapi import HTTPException

from .config import get_settings
from .kafka_publisher import get_publisher
from .providers.polar import DAILY_EVENTS, PolarProvider
from .storage import get_store

logger = logging.getLogger(__name__)


def accept_notification(raw, headers, data, store):
    event = headers.get("polar-webhook-event")
    if not event or event != data.get("event"):
        raise HTTPException(400, "Invalid Polar event")
    secret = get_settings().polar_webhook_secret
    if not secret:
        # AccessLink sends the first PING before it issues the signing key.
        if event == "PING":
            return {"status": "ok", "signature_verified": False}
        raise HTTPException(503, "Polar webhook signing key is missing")
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), headers.get("polar-webhook-signature", "").encode()):
        raise HTTPException(403, "Invalid Polar signature")
    if event == "PING":
        return {"status": "ok", "signature_verified": True}
    if not get_settings().polar_cloud_available:
        raise HTTPException(503, "Polar Flow is unavailable for this study")
    if event not in DAILY_EVENTS and event != "EXERCISE":
        return {"status": "ignored"}
    try:
        uid = str(data["user_id"])
        if not re.fullmatch(r"[1-9][0-9]*", uid):
            raise ValueError
        occurred = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
        if occurred.tzinfo is None:
            raise ValueError
        if event == "EXERCISE":
            entity = data["entity_id"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", entity):
                raise ValueError
        else:
            entity = date.fromisoformat(data["date"]).isoformat()
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        raise HTTPException(400, "Invalid Polar notification fields") from exc
    key = hashlib.sha256(f"{event}/{uid}/{entity}/{occurred.isoformat()}".encode()).hexdigest()
    store.queue_polar_event(uid, key, event, entity, occurred)
    return {"status": "received"}


def polar_batches(payload):
    """Bound Kafka messages even when a day contains high-frequency HR samples."""
    document = payload.model_dump(mode="json")
    categories = document["measurements"]
    for category, rows in categories.items():
        for offset in range(0, len(rows), 250):
            batch = {name: [] for name in categories}
            batch[category] = rows[offset : offset + 250]
            yield {**document, "measurements": batch}


def publish_readings(payload, publisher):
    return all(publisher.publish_payload(batch) for batch in polar_batches(payload))


async def deliver_next(store, provider, publisher):
    job = store.next_polar_event()
    if not job:
        return False
    conn, key, item = job
    retry_after = 0
    try:
        payload = await provider.fetch_event(conn, item["event"], item["entity"])
        if store.get_connection("polar", conn["patient_id"]) is not conn or conn.get("disconnecting"):
            return True
        m = payload.measurements
        if not (m.instantaneous or m.duration or m.cumulative):
            raise ValueError("Polar has not supplied readings for the event")
        if not publish_readings(payload, publisher):
            raise RuntimeError("Kafka did not acknowledge delivery")
    except Exception as exc:
        if isinstance(exc, httpx.HTTPStatusError):
            delay = exc.response.headers.get("Retry-After", "")
            if delay.isdecimal():
                retry_after = int(delay)
        logger.warning("Polar %s delivery deferred (%s)", item["event"], type(exc).__name__)
        store.finish_polar_event(conn, key, success=False, retry_after=retry_after)
    else:
        store.finish_polar_event(conn, key, success=True)
    return True


async def run_polar_worker():
    while True:
        try:
            settings = get_settings()
            if settings.polar_cloud_available and settings.polar_webhook_secret and await deliver_next(
                get_store(), PolarProvider(), get_publisher()
            ):
                await asyncio.sleep(0)
                continue
        except Exception:
            logger.exception("Polar delivery worker could not update its queue")
        await asyncio.sleep(2)
