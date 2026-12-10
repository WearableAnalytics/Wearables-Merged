import json
import stat

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.register_polar_webhook import EVENTS, REGISTRY, configure
from app.storage import ConnectionStore, get_store


CALLBACK = "https://study.example/cloud/webhooks/polar"
CREDENTIALS = ("test-client", "test-secret")


def test_register_then_verify_against_receiver(tmp_path, monkeypatch):
    key_path = tmp_path / "webhook.key"
    hooks = []
    secret = "local-fixture-signing-key"
    monkeypatch.delenv("POLAR_WEBHOOK_SECRET", raising=False)
    store = ConnectionStore(str(tmp_path / "connections.json"))
    monkeypatch.setitem(app.dependency_overrides, get_store, lambda: store)
    endpoint = TestClient(app)

    def send(request):
        if request.url == REGISTRY:
            assert request.headers["authorization"].startswith("Basic ")
            if request.method == "GET":
                return httpx.Response(200, json={"data": hooks})
            assert request.method == "POST"
            registration = json.loads(request.content)
            assert registration == {"events": EVENTS, "url": CALLBACK}
            hooks.append({**registration, "active": True})
            return httpx.Response(201, json={"data": {"signature_secret_key": secret}})
        assert str(request.url) == CALLBACK
        assert request.method == "POST" and "authorization" not in request.headers
        response = endpoint.post("/webhooks/polar", content=request.content, headers=request.headers)
        return httpx.Response(response.status_code, json=response.json())

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        configure(client, CALLBACK, key_path, CREDENTIALS, check=False)
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
        assert key_path.read_text() == secret + "\n"
        with pytest.raises(ValueError, match="already has"):
            configure(client, CALLBACK, key_path, CREDENTIALS, check=False)
        with pytest.raises(ValueError, match="Unexpected Wearables"):
            configure(client, CALLBACK, key_path, CREDENTIALS, check=True)
        monkeypatch.setenv("POLAR_WEBHOOK_SECRET", secret)
        get_settings.cache_clear()
        configure(client, CALLBACK, key_path, CREDENTIALS, check=True)
        key_path.write_text("wrong-key")
        with pytest.raises(ValueError, match="403"):
            configure(client, CALLBACK, key_path, CREDENTIALS, check=True)
        assert store.next_polar_event() is None


@pytest.mark.parametrize("reply", [{"status": "ok"}, {"published_batches": 0}])
def test_legacy_or_generic_receiver_cannot_reserve_subscription(tmp_path, reply):
    key_path = tmp_path / "webhook.key"

    def send(request):
        if request.url == REGISTRY:
            assert request.method == "GET"
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json=reply)

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        with pytest.raises(ValueError, match="Unexpected Wearables"):
            configure(client, CALLBACK, key_path, CREDENTIALS, check=False)
    assert not key_path.exists()


@pytest.mark.parametrize("hook", [
    {"url": "https://other.example/cloud/webhooks/polar", "active": True, "events": EVENTS},
    {"url": CALLBACK, "active": False, "events": EVENTS},
    {"url": CALLBACK, "active": True, "events": ["EXERCISE"]},
])
def test_invalid_registration_is_read_only(tmp_path, hook):
    def send(request):
        assert request.method == "GET" and request.url == REGISTRY
        return httpx.Response(200, json={"data": [hook]})

    with httpx.Client(transport=httpx.MockTransport(send)) as client, pytest.raises(ValueError):
        configure(client, CALLBACK, tmp_path / "unused", CREDENTIALS, check=True)


def test_failed_creation_leaves_no_key_and_preserves_existing_file(tmp_path):
    key_path = tmp_path / "webhook.key"
    posts = []

    def send(request):
        if str(request.url) == CALLBACK:
            return httpx.Response(200, json={"status": "ok", "signature_verified": False})
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        posts.append(request)
        return httpx.Response(409)

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        with pytest.raises(ValueError, match="409"):
            configure(client, CALLBACK, key_path, CREDENTIALS, check=False)
        assert not key_path.exists()
        key_path.write_text("original")
        with pytest.raises(FileExistsError):
            configure(client, CALLBACK, key_path, CREDENTIALS, check=False)
        assert key_path.read_text() == "original" and len(posts) == 1
