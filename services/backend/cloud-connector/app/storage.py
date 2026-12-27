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
        self._sync_windows: Dict[str, Dict[str, Any]] = {}
        self._patient_preferences: Dict[str, Dict[str, Any]] = {}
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
                self._sync_windows = data.get("sync_windows", {})
                self._patient_preferences = data.get("patient_preferences", {})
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
                    json.dump({
                        "connections": self._connections,
                        "pending_states": self._pending_states,
                        "polar_selections": self._polar_selections,
                        "sync_windows": self._sync_windows,
                        "patient_preferences": self._patient_preferences,
                    }, f)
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
        allow_pre_auth: bool = False,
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
                "allow_pre_auth": bool(allow_pre_auth),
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
        allow_pre_auth_history: Optional[bool] = None,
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
            resolved_pre_auth = (
                bool(allow_pre_auth_history)
                if allow_pre_auth_history is not None
                else bool(existing.get("allow_pre_auth_history", False))
            )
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
                "allow_pre_auth_history": resolved_pre_auth,
                "linked_at": existing.get("linked_at", now.isoformat()),
                "last_synced_at": existing.get("last_synced_at", existing.get("linked_at", now.isoformat())),
                "last_data_at": existing.get("last_data_at"),
                "last_reconciled_at": existing.get("last_reconciled_at"),
                "last_gap_probed_at": existing.get("last_gap_probed_at"),
                "pending_catchup_from": existing.get("pending_catchup_from"),
                "pending_catchup_not_before": existing.get("pending_catchup_not_before"),
                "auth_status": "ok",
                "auth_error": None,
                "auth_failed_at": None,
                "updated_at": now.isoformat(),
            }
            if provider.lower() == "polar":
                record["device_timezone"] = device_timezone or existing.get("device_timezone")
                if existing.get("provider_user_id") != provider_user_id:
                    record["linked_at"] = record["last_synced_at"] = now.isoformat()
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

    def set_pre_auth_history(
        self, provider: str, patient_id: str, allow: bool
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            conn["allow_pre_auth_history"] = bool(allow)
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return conn

    def update_last_synced_at(
        self, provider: str, patient_id: str, synced_at: datetime
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            conn["last_synced_at"] = synced_at.isoformat()
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return conn

    def update_last_data_at(
        self, provider: str, patient_id: str, data_at: datetime
    ) -> Optional[Dict[str, Any]]:
        """Updates last_data_at when a newer measurement timestamp arrives"""
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            target = data_at if data_at.tzinfo is not None else data_at.replace(tzinfo=timezone.utc)
            existing_raw = conn.get("last_data_at")
            if existing_raw:
                try:
                    existing_dt = datetime.fromisoformat(existing_raw)
                    if existing_dt.tzinfo is None:
                        existing_dt = existing_dt.replace(tzinfo=timezone.utc)
                    if target <= existing_dt:
                        return conn
                except ValueError:
                    pass
            conn["last_data_at"] = target.isoformat()
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return conn

    def update_last_reconciled_at(
        self, provider: str, patient_id: str, reconciled_at: datetime
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            conn["last_reconciled_at"] = reconciled_at.isoformat()
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return conn

    def update_last_gap_probed_at(
        self, provider: str, patient_id: str, probed_at: datetime
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            conn["last_gap_probed_at"] = probed_at.isoformat()
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return conn

    def set_pending_catchup_from(
        self,
        provider: str,
        patient_id: str,
        catchup_from: Optional[datetime],
        *,
        not_before: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        """Schedules (or clears) a one-shot follow-up catch-up window for delayed BLE/cloud indexing"""
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            if catchup_from is None:
                if (
                    conn.get("pending_catchup_from") is None
                    and conn.get("pending_catchup_not_before") is None
                ):
                    return conn
                conn["pending_catchup_from"] = None
                conn["pending_catchup_not_before"] = None
            else:
                target = (
                    catchup_from
                    if catchup_from.tzinfo is not None
                    else catchup_from.replace(tzinfo=timezone.utc)
                )
                changed = False
                existing_raw = conn.get("pending_catchup_from")
                keep_existing_from = False
                if existing_raw:
                    try:
                        existing_dt = datetime.fromisoformat(existing_raw)
                        if existing_dt.tzinfo is None:
                            existing_dt = existing_dt.replace(tzinfo=timezone.utc)
                        if existing_dt <= target:
                            keep_existing_from = True
                    except ValueError:
                        pass
                if not keep_existing_from:
                    conn["pending_catchup_from"] = target.isoformat()
                    changed = True
                if not_before is not None:
                    nb_target = (
                        not_before
                        if not_before.tzinfo is not None
                        else not_before.replace(tzinfo=timezone.utc)
                    )
                    keep_existing_nb = False
                    existing_nb_raw = conn.get("pending_catchup_not_before")
                    if existing_nb_raw:
                        try:
                            existing_nb_dt = datetime.fromisoformat(existing_nb_raw)
                            if existing_nb_dt.tzinfo is None:
                                existing_nb_dt = existing_nb_dt.replace(tzinfo=timezone.utc)
                            if existing_nb_dt >= nb_target:
                                keep_existing_nb = True
                        except ValueError:
                            pass
                    if not keep_existing_nb:
                        conn["pending_catchup_not_before"] = nb_target.isoformat()
                        changed = True
                if not changed:
                    return conn
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return conn

    def mark_auth_failed(
        self, provider: str, patient_id: str, error: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Marks a linked connection as requiring re-authentication (expired/revoked OAuth token)"""
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_error = (error or "").strip()[:300] or None
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            conn["auth_status"] = "reauth_required"
            conn["auth_error"] = clean_error
            if not conn.get("auth_failed_at"):
                conn["auth_failed_at"] = now_iso
            conn["updated_at"] = now_iso
            self._persist()
            return conn

    def clear_auth_failed(
        self, provider: str, patient_id: str
    ) -> Optional[Dict[str, Any]]:
        """Clears a previous reauth_required flag after a successful token refresh or sync"""
        with self._lock:
            conn = self._connections.get(self._key(provider, patient_id))
            if not conn:
                return None
            if (
                conn.get("auth_status") in (None, "ok")
                and not conn.get("auth_error")
                and not conn.get("auth_failed_at")
            ):
                return conn
            conn["auth_status"] = "ok"
            conn["auth_error"] = None
            conn["auth_failed_at"] = None
            conn["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._persist()
            return conn

    def iter_connections_with_tokens(
        self, provider: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        provider_lower = provider.lower() if provider else None
        with self._lock:
            return [
                dict(conn)
                for conn in self._connections.values()
                if not provider_lower or conn.get("provider") == provider_lower
            ]

    def get_patient_preferences(self, patient_id: str) -> Dict[str, Any]:
        with self._lock:
            entry = self._patient_preferences.get(patient_id)
            return dict(entry) if entry else {}

    def set_local_health_sync_enabled(self, patient_id: str, enabled: bool) -> Dict[str, Any]:
        with self._lock:
            entry = dict(self._patient_preferences.get(patient_id, {}))
            entry["local_health_sync_enabled"] = bool(enabled)
            entry["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._patient_preferences[patient_id] = entry
            self._persist()
            return dict(entry)

    def delete_connection(self, provider: str, patient_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            key = self._key(provider, patient_id)
            removed = self._connections.pop(key, None)
            prefix = key + ":"
            windows = {k: v for k, v in self._sync_windows.items() if k.startswith(prefix)}
            for k in windows:
                del self._sync_windows[k]
            if removed is not None or windows:
                try:
                    self._persist()
                except OSError:
                    if removed is not None:
                        self._connections[key] = removed
                    self._sync_windows.update(windows)
                    raise
            return removed

    def should_skip_sync_window(
        self,
        key: str,
        *,
        max_attempts: int = 3,
        now: Optional[datetime] = None,
    ) -> tuple[bool, Optional[str]]:
        """Prevents infinite retry loops for triggered or exhausted windows"""
        with self._lock:
            entry = self._sync_windows.get(key)
            if not entry:
                return False, None
            status = entry.get("status")
            if status in ("triggered", "already_requested"):
                return True, f"already_{status}"
            if status == "failed_permanent":
                return True, "failed_permanent"
            attempts = int(entry.get("attempts", 0))
            if attempts >= max_attempts:
                return True, "max_attempts_reached"
            next_retry_raw = entry.get("next_retry_at")
            if next_retry_raw:
                try:
                    next_retry = datetime.fromisoformat(next_retry_raw)
                    current = now or datetime.now(timezone.utc)
                    if current < next_retry:
                        return True, "cooldown_active"
                except ValueError:
                    pass
            return False, None

    def record_sync_window(
        self,
        key: str,
        *,
        status: str,
        status_code: Optional[int] = None,
        error: Optional[str] = None,
        max_attempts: int = 3,
        next_retry_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            existing = self._sync_windows.get(key, {})
            attempts = int(existing.get("attempts", 0)) + 1
            effective_status = (
                "failed_permanent"
                if status == "failed_retryable" and attempts >= max_attempts
                else status
            )
            record = {
                "status": effective_status,
                "attempts": attempts,
                "last_status_code": status_code,
                "last_error": error,
                "next_retry_at": next_retry_at.isoformat() if next_retry_at else None,
                "updated_at": now_iso,
            }
            self._sync_windows[key] = record
            self._persist()
            return record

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
        now_ts = int(time.time())
        results = []
        with self._lock:
            for conn in self._connections.values():
                if provider_lower and conn.get("provider") != provider_lower:
                    continue
                if patient_id is not None and conn.get("patient_id") != patient_id:
                    continue
                auth_status = conn.get("auth_status") or "ok"
                auth_error = conn.get("auth_error")
                expires_at = conn.get("expires_at")
                if (
                    auth_status != "reauth_required"
                    and not conn.get("refresh_token")
                    and expires_at is not None
                    and now_ts >= int(expires_at)
                ):
                    auth_status = "reauth_required"
                    auth_error = auth_error or "Access token expired"
                results.append(
                    {
                        "provider": conn["provider"],
                        "patient_id": conn["patient_id"],
                        "provider_user_id": conn.get("provider_user_id"),
                        "permissions": conn.get("permissions", []),
                        "scope": conn.get("scope", ""),
                        "allow_pre_auth_history": bool(conn.get("allow_pre_auth_history", False)),
                        "expires_at": expires_at,
                        "linked_at": conn.get("linked_at"),
                        "last_synced_at": conn.get("last_synced_at"),
                        "last_data_at": conn.get("last_data_at"),
                        "updated_at": conn.get("updated_at"),
                        "auth_status": auth_status,
                        "auth_error": auth_error,
                        "auth_failed_at": conn.get("auth_failed_at"),
                    }
                )
        return results


_store_instance: Optional[ConnectionStore] = None


def get_store() -> ConnectionStore:
    global _store_instance
    if _store_instance is None:
        _store_instance = ConnectionStore()
    return _store_instance
