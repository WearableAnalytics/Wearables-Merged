"""Create synthetic Grafana session credentials in the private Minikube state."""

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from prepare import create_configmap, private_directory, secret, secret_value


def main(state):
    os.umask(0o077)
    private_directory(state)
    fixture = {
        key: str(uuid4())
        for key in ("actor", "patient", "case")
    }
    fixture["session"] = secrets.token_hex(32)
    (state / "dashboard-session.json").write_text(json.dumps(fixture))
    key = subprocess.check_output(["openssl", "genrsa", "2048"], text=True)
    public = subprocess.check_output(
        ["openssl", "pkey", "-pubout"], input=key, text=True
    )
    public_key = state / "grafana-public.pem"
    public_key.write_text(public)
    create_configmap("grafana-staff-jwt", files=(f"--from-file=key.pem={public_key}",))
    secret(
        "telemetry-grafana-session-fixture",
        {
            "FIXTURE_SESSION": fixture["session"],
            "FIXTURE_ACTOR": fixture["actor"],
            "FIXTURE_PATIENT": fixture["patient"],
            "FIXTURE_CASE": fixture["case"],
            "APP_JWT_SECRET": secret_value("importservice-secrets", "JWT_SECRET"),
            "GRAFANA_JWT_PRIVATE_KEY": key,
        },
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
