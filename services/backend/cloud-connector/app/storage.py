import json
import tempfile
import time
import logging
import os
import threading
import secrets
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
        self._polar_exchanges = set()
        self._polar_selections = {}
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
                self._polar_selections = data.get("polar_selections", {})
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
                    json.dump({"connections": self._connections, "pending_states": self._pending_states, "polar_selections": self._polar_selections}, f)
                    f.flush()
                    os.fsync(f.fileno())
                    os.replace(f.name, self._storage_path)
                finally:
                    if os.path.exists(f.name):
                        os.unlink(f.name)

    def polar_source(self, patient_id):
        with self._lock:
            link = self.get_connection("polar", patient_id)
            if link:
                return {"mode": "disconnecting" if link.get("disconnecting") else "flow"}
            selection = self._polar_selections.get(patient_id, {})
            if selection.get("mode") == "pending" and selection["until"] <= time.time():
                return {"mode": "none"}
            return {k: selection[k] for k in ("mode", "id")} if selection else {"mode": "none"}

    def begin_polar_exchange(self, patient_id, selection_id):
        with self._lock:
            selection = self._polar_selections.get(patient_id, {})
            if (not selection_id or selection.get("id") != selection_id
                    or selection.get("until", 0) <= time.time() or patient_id in self._polar_exchanges):
                raise ValueError("Polar sign-in is no longer current. Start again in Wearables.")
            self._polar_exchanges.add(patient_id)

    def end_polar_exchange(self, patient_id):
        with self._lock:
            self._polar_exchanges.discard(patient_id)

    def change_polar_bluetooth(self, patient_id, *, release_id=None):
        with self._lock:
            if patient_id in self._polar_exchanges:
                raise ValueError("Polar sign-in is finishing. Refresh in a moment.")
            current = self.polar_source(patient_id)
            if release_id is None:
                if current["mode"] == "bluetooth":
                    return current
                if current["mode"] != "none":
                    raise ValueError("Disconnect Polar Flow or cancel its sign-in first.")
                selection = {"mode": "bluetooth", "id": secrets.token_hex(16)}
            else:
                if current.get("id") != release_id:
                    raise ValueError("The Polar source changed. Refresh and try again.")
                selection = None
            previous = self._polar_selections.pop(patient_id, None)
            if selection:
                self._polar_selections[patient_id] = selection
            try:
                self._persist()
            except OSError:
                self._polar_selections.pop(patient_id, None)
                if previous:
                    self._polar_selections[patient_id] = previous
                raise
            return self.polar_source(patient_id)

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
            selection_id = None
            previous = self._polar_selections.get(patient_id)
            if provider.lower() == "polar":
                if patient_id in self._polar_exchanges:
                    raise ValueError("Polar sign-in is finishing. Refresh in a moment.")
                active = self.get_connection("polar", patient_id)
                if active and (str(active["provider_user_id"]).isdecimal() or active.get("disconnecting")):
                    raise ValueError("Polar Flow is already linked. Disconnect it before linking again.")
                if self.polar_source(patient_id)["mode"] == "bluetooth":
                    raise ValueError("Disconnect direct Bluetooth before connecting Polar Flow.")
                selection_id = secrets.token_hex(16)
                self._polar_selections[patient_id] = {
                    "mode": "pending", "id": selection_id, "until": time.time() + 600,
                }
            self._pending_states[state] = {
                "source_selection": selection_id,
                "provider": provider.lower(),
                "patient_id": patient_id,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
                "return_url": return_url,
                "device_timezone": device_timezone,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            try:
                self._persist()
            except OSError:
                self._pending_states.pop(state, None)
                if provider.lower() == "polar":
                    self._polar_selections.pop(patient_id, None)
                    if previous:
                        self._polar_selections[patient_id] = previous
                raise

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
        oauth_selection: Optional[str] = None,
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
                selection = self._polar_selections.get(patient_id, {})
                if selection.get("mode") == "bluetooth":
                    raise ValueError("Direct Bluetooth is selected")
                if oauth_selection is not None and (
                    selection.get("id") != oauth_selection or patient_id not in self._polar_exchanges
                ):
                    raise ValueError("The Polar sign-in is no longer current")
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
            if oauth_selection is not None:
                self._polar_selections.pop(patient_id, None)
            self._connections[key] = record
            try:
                self._persist()
            except OSError:
                if oauth_selection is not None:
                    self._polar_selections[patient_id] = selection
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
            key = self._key(provider, patient_id)
            removed = self._connections.pop(key, None)
            if removed is not None:
                try:
                    self._persist()
                except OSError:
                    self._connections[key] = removed
                    raise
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
