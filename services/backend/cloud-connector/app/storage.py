import json
import tempfile
import time
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .config import get_settings

logger = logging.getLogger(__name__)


class ConnectionStore:
    """Manages pending OAuth 2.0 PKCE states and linked patient <-> provider accounts"""

    def __init__(self, storage_path: Optional[str] = None):
        self._settings = get_settings()
        self._storage_path = storage_path or self._settings.storage_path
        self._lock = threading.RLock()
        self._pending_states: Dict[str, Dict[str, Any]] = {}
        self._connections: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _key(self, provider: str, patient_id: str) -> str:
        return f"{provider.lower()}:{patient_id}"

    def _load(self) -> None:
        with self._lock:
            if not self._storage_path or not os.path.exists(self._storage_path):
                return
            try:
                with open(self._storage_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._connections = data.get("connections", {})
                self._pending_states = data.get("pending_states", {})
            except (OSError, ValueError) as exc:
                raise RuntimeError("Cannot load cloud connections store") from exc

    def _persist(self) -> None:
        with self._lock:
            if not self._storage_path:
                return
            parent = os.path.dirname(self._storage_path) or "."
            os.makedirs(parent, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=parent, delete=False) as f:
                try:
                    json.dump({"connections": self._connections, "pending_states": self._pending_states}, f)
                    f.flush()
                    os.fsync(f.fileno())
                    os.replace(f.name, self._storage_path)
                finally:
                    if os.path.exists(f.name):
                        os.unlink(f.name)

    def save_pending_state(
        self,
        state: str,
        provider: str,
        patient_id: str,
        code_verifier: str,
        redirect_uri: str,
        return_url: Optional[str] = None,
        device_timezone: Optional[str] = None,
    ) -> None:
        with self._lock:
            self._pending_states[state] = {
                "provider": provider.lower(),
                "patient_id": patient_id,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
                "return_url": return_url,
                "device_timezone": device_timezone,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            self._persist()

    def pop_pending_state(self, state: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            entry = self._pending_states.pop(state, None)
            if entry is not None:
                self._persist()
            return entry

    def save_connection(
        self,
        provider: str,
        patient_id: str,
        provider_user_id: str,
        access_token: str,
        refresh_token: Optional[str] = None,
        expires_in: Optional[int] = None,
        refresh_token_expires_in: Optional[int] = None,
        scope: Optional[str] = None,
        permissions: Optional[List[str]] = None,
        device_timezone: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        now_ts = int(now.timestamp())
        effective_expires_in = max(0, int(expires_in) - 600) if expires_in else 85800 # Safety buffer
        expires_at = now_ts + effective_expires_in
        refresh_expires_at = (
            now_ts + int(refresh_token_expires_in) - 600 if refresh_token_expires_in else None
        )

        with self._lock:
            key = self._key(provider, patient_id)
            if provider.lower() == "polar":
                owner = self.get_connection_by_provider_user_id("polar", provider_user_id)
                if owner and (owner["patient_id"] != patient_id or owner.get("disconnecting")):
                    raise ValueError("Polar account already linked")
            existing = self._connections.get(key, {})
            previous_uid = str(existing.get("provider_user_id", ""))
            if provider.lower() == "polar" and previous_uid.isdecimal() and previous_uid != provider_user_id:
                raise ValueError("Disconnect the existing Polar account first")
            record = {
                "provider": provider.lower(),
                "patient_id": patient_id,
                "provider_user_id": provider_user_id,
                "access_token": access_token,
                "refresh_token": refresh_token or existing.get("refresh_token"),
                "expires_at": expires_at,
                "refresh_expires_at": refresh_expires_at,
                "scope": scope or existing.get("scope", ""),
                "permissions": permissions if permissions is not None else existing.get("permissions", []),
                "linked_at": existing.get("linked_at", now.isoformat()),
                "updated_at": now.isoformat(),
            }
            if provider.lower() == "polar":
                record["device_timezone"] = device_timezone or existing.get("device_timezone")
                if existing.get("provider_user_id") != provider_user_id:
                    record["linked_at"] = now.isoformat()
                else:
                    record["events"] = existing.get("events", {})
            self._connections[key] = record
            try:
                self._persist()
            except OSError:
                if existing:
                    self._connections[key] = existing
                else:
                    del self._connections[key]
                raise
            return record

    def get_connection(self, provider: str, patient_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._connections.get(self._key(provider, patient_id))

    def get_connection_by_provider_user_id(
        self, provider: str, provider_user_id: str
    ) -> Optional[Dict[str, Any]]:
        provider_lower = provider.lower()
        with self._lock:
            for conn in self._connections.values():
                if (
                    conn.get("provider") == provider_lower
                    and conn.get("provider_user_id") == provider_user_id
                ):
                    return conn
        return None

    def pause_polar_link(self, patient_id):
        with self._lock:
            conn = self.get_connection("polar", patient_id)
            if conn:
                conn["disconnecting"] = True
                conn["events"] = {}
                self._persist()
            return conn

    def queue_polar_event(self, uid, key, event, entity, occurred):
        with self._lock:
            conn = self.get_connection_by_provider_user_id("polar", uid)
            if not conn or conn.get("disconnecting") or occurred < datetime.fromisoformat(conn["linked_at"]).replace(microsecond=0):
                return
            events = conn.setdefault("events", {})
            for old in [k for k, v in events.items() if v.get("done", float("inf")) < time.time() - 14 * 86400]:
                del events[old]
            if key not in events:
                events[key] = {"event": event, "entity": entity, "attempts": 0, "next": 0}
            self._persist()

    def next_polar_event(self):
        with self._lock:
            for conn in self._connections.values():
                if conn["provider"] != "polar":
                    continue
                for key, item in conn.get("events", {}).items():
                    if "done" not in item and item["next"] <= time.time():
                        return conn, key, item
        return None

    def finish_polar_event(self, conn, key, *, success, retry_after=0):
        with self._lock:
            if self.get_connection("polar", conn["patient_id"]) is not conn or conn.get("disconnecting"):
                return
            item = conn["events"][key]
            if success:
                item["done"] = time.time()
            else:
                item["attempts"] += 1
                item["next"] = time.time() + max(retry_after, min(3600, 5 * 2 ** min(10, item["attempts"])))
            self._persist()

    def resolve_patient_id(self, provider: str, provider_user_id: str) -> Optional[str]:
        conn = self.get_connection_by_provider_user_id(provider, provider_user_id)
        return conn.get("patient_id") if conn else None

    def update_permissions(
        self, provider: str, provider_user_id: str, permissions: List[str]
    ) -> bool:
        with self._lock:
            conn = self.get_connection_by_provider_user_id(provider, provider_user_id)
            if not conn:
                return False
            conn["permissions"] = permissions
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return True

    def delete_connection(self, provider: str, patient_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            removed = self._connections.pop(self._key(provider, patient_id), None)
            if removed is not None:
                self._persist()
            return removed

    def delete_connection_by_provider_user_id(
        self, provider: str, provider_user_id: str
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self.get_connection_by_provider_user_id(provider, provider_user_id)
            if not conn:
                return None
            return self.delete_connection(provider, conn["patient_id"])

    def list_connections(
        self, provider: Optional[str] = None, patient_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        provider_lower = provider.lower() if provider else None
        results = []
        with self._lock:
            for conn in self._connections.values():
                if provider_lower and conn.get("provider") != provider_lower:
                    continue
                if patient_id is not None and conn.get("patient_id") != patient_id:
                    continue
                results.append(
                    {
                        "provider": conn["provider"],
                        "patient_id": conn["patient_id"],
                        "provider_user_id": conn.get("provider_user_id"),
                        "permissions": conn.get("permissions", []),
                        "scope": conn.get("scope", ""),
                        "expires_at": conn.get("expires_at"),
                        "linked_at": conn.get("linked_at"),
                        "updated_at": conn.get("updated_at"),
                    }
                )
        return results


_store_instance: Optional[ConnectionStore] = None


def get_store() -> ConnectionStore:
    global _store_instance
    if _store_instance is None:
        _store_instance = ConnectionStore()
    return _store_instance
