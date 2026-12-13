"""Register or verify this AccessLink client's webhook on the shared cloud connector."""

import argparse
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .providers.polar import DAILY_EVENTS


REGISTRY = "https://www.polaraccesslink.com/v3/webhooks"
EVENTS = ["EXERCISE", *DAILY_EVENTS]


def check_receiver(client, url, key=None):
    body = json.dumps({"event": "PING", "timestamp": datetime.now(timezone.utc).isoformat()}).encode()
    headers = {"Content-Type": "application/json", "Polar-Webhook-Event": "PING"}
    if key is not None:
        headers["Polar-Webhook-Signature"] = hmac.new(key, body, hashlib.sha256).hexdigest()
    response = client.post(url, content=body, headers=headers)
    if response.status_code != 200:
        raise ValueError(f"Wearables PING returned HTTP {response.status_code}. Check the deployed receiver and its signing key.")
    try:
        result = response.json()
    except ValueError:
        result = None
    expect_verified = key is not None
    if (
        not isinstance(result, dict)
        or result.get("status") != "ok"
        or result.get("signature_verified") is not expect_verified
    ):
        raise ValueError("Unexpected Wearables PING response. Check the URL, deployed Polar branch and signing-key configuration.")


def configure(client, url, key_file, credentials, *, check):
    # Basic auth belongs only on Polar's registry, never on a callback to Wearables.
    response = client.get(REGISTRY, auth=credentials)
    response.raise_for_status()
    hooks = response.json()["data"]
    if not isinstance(hooks, list):
        raise ValueError("Unexpected Polar registry response.")
    if check:
        if len(hooks) != 1 or hooks[0].get("url") != url:
            raise ValueError("This client has no webhook at the specified URL.")
        hook = hooks[0]
        if hook.get("active") is not True or not set(EVENTS).issubset(hook.get("events", [])):
            raise ValueError("The registered webhook is inactive or is missing required subscriptions.")
        key = key_file.read_bytes().rstrip(b"\r\n")
        if not key:
            raise ValueError("The signing-key file is empty.")
        check_receiver(client, url, key)
        return "Polar registration and signed HTTPS PING verified. Check a new Flow event for actual delivery."
    if hooks:
        raise ValueError("This client already has a webhook. Use --check to verify it. No registration was changed.")

    check_receiver(client, url)
    # Reserve the private path before asking Polar for its one-time key.
    with os.fdopen(os.open(key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        try:
            response = client.post(REGISTRY, auth=credentials, json={"events": EVENTS, "url": url})
            if response.status_code != 201:
                raise ValueError(f"Polar returned HTTP {response.status_code} during creation. Check the registry before retrying.")
            key = response.json()["data"]["signature_secret_key"]
            if not isinstance(key, str) or not key or key != key.strip():
                raise ValueError("Polar returned an invalid signing key. Check the registration before retrying.")
        except (httpx.RequestError, KeyError, TypeError, ValueError):
            key_file.unlink()
            raise
        out.write(key + "\n")
        out.flush()
        os.fsync(out.fileno())
    return "Webhook registered. Install the saved key as POLAR_WEBHOOK_SECRET and run --check after the connector picks it up."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify existing registration and signing key without changing the subscription")
    parser.add_argument("url", help="Public HTTPS URL ending in /webhooks/polar")
    parser.add_argument("key_file", type=Path, help="Private signing-key file (must be new when registering)")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or not url.path.endswith("/webhooks/polar")
    ):
        parser.error("Use the public HTTPS Polar webhook URL")
    credentials = (os.getenv("POLAR_CLIENT_ID"), os.getenv("POLAR_CLIENT_SECRET"))
    if not all(credentials):
        parser.error("Set POLAR_CLIENT_ID and POLAR_CLIENT_SECRET")
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            print(configure(client, args.url, args.key_file, credentials, check=args.check))
    except httpx.RequestError as exc:
        parser.exit(1, f"Could not complete the HTTPS request ({type(exc).__name__}). Check the registration before retrying.\n")
    except httpx.HTTPStatusError as exc:
        parser.exit(1, f"Polar registry returned HTTP {exc.response.status_code}.\n")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Webhook setup failed: {exc}\n")


if __name__ == "__main__":
    main()
