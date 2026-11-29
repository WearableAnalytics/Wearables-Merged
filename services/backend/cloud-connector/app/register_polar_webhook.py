"""Register the client's one AccessLink v3 webhook after its HTTPS endpoint is reachable."""

import argparse
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .providers.polar import DAILY_EVENTS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Public HTTPS URL ending in /webhooks/polar")
    parser.add_argument("key_file", type=Path, help="New private file outside the repository")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or not url.path.endswith("/webhooks/polar")
    ):
        parser.error("Use the public HTTPS Polar webhook URL")
    creds = (os.environ.get("POLAR_CLIENT_ID"), os.environ.get("POLAR_CLIENT_SECRET"))
    if not all(creds):
        parser.error("Set POLAR_CLIENT_ID and POLAR_CLIENT_SECRET")
    # Reserve the private destination before Polar issues its one-time signing key.
    with os.fdopen(os.open(args.key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        response = httpx.post(
            "https://www.polaraccesslink.com/v3/webhooks",
            auth=creds,
            json={"events": ["EXERCISE", *DAILY_EVENTS], "url": args.url},
            timeout=30,
        )
        if response.status_code != 201:
            args.key_file.unlink()
            parser.exit(
                1, f"Polar returned HTTP {response.status_code}. Check the endpoint and existing webhook.\n"
            )
        out.write(response.json()["data"]["signature_secret_key"] + "\n")
        out.flush()
        os.fsync(out.fileno())
    print("Webhook registered. Install the saved key as POLAR_WEBHOOK_SECRET in the connector.")


if __name__ == "__main__":
    main()
