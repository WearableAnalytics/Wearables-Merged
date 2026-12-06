"""Run the deployment check for the mock hospital case on the local Compose stack."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit

from init_env import read_env
from login_link import login_link

LOCAL = Path(__file__).resolve().parent
ORIGIN = "http://localhost"
CHECK = LOCAL.parents[1] / "services/backend/importservice/app/deployment_check.py"


@contextmanager
def demo_credentials():
    values = read_env(LOCAL / ".env")
    link = login_link(values, values["ADMIN_EMAILS"].split(",")[0], "http://127.0.0.1:8000", ORIGIN + "/api")
    url = urlsplit(link)
    session = HTTPConnection("localhost", timeout=10)
    try:
        # Consume the one-use local login. The redirect is for web clients.
        session.request("GET", url.path + "?" + url.query)
        response = session.getresponse()
        cookies = SimpleCookie()
        for header, value in response.getheaders():
            if header.lower() == "set-cookie":
                cookies.load(value)
        response.read()
        if response.status != 302 or not cookies.get("jwt") or not cookies["jwt"].value:
            raise RuntimeError("The local one-use login did not establish a session")

        def post(path, body):
            connection = HTTPConnection("localhost", timeout=10)
            try:
                connection.request("POST", "/api/" + path, json.dumps(body), {
                    "Origin": ORIGIN, "Content-Type": "application/json", "Cookie": "jwt=" + cookies["jwt"].value,
                })
                result = connection.getresponse()
                data = result.read()
                if result.status not in (200, 201):
                    raise RuntimeError(f"Local demo setup: {path} returned HTTP {result.status}")
                return json.loads(data)
            finally:
                connection.close()

        case = post("cases/from-hospital-case", {"hospitalCaseId": "C-000000"})
        token = post("researcher/api-tokens", {"name": "Temporary deployment demo"})
        try:
            yield {
                "SMOKE_BASE_URL": ORIGIN,
                "SMOKE_CASE_TOKEN": case["caseToken"],
                "SMOKE_PATIENT_ID": case["patientId"],
                "SMOKE_EXPORT_TOKEN": token["token"],
            }
        finally:
            post("researcher/api-tokens/" + token["id"] + "/revoke", {})
    finally:
        session.close()


if __name__ == "__main__":
    try:
        with demo_credentials() as credentials:
            result = subprocess.run([sys.executable, str(CHECK)], env=os.environ | credentials)
        sys.exit(result.returncode)
    except (OSError, ValueError, RuntimeError) as exc:
        # Some setup errors include the one-use login URL. Print only our own sanitized messages.
        print(str(exc) if isinstance(exc, RuntimeError) else "Local demo setup failed. Check the Compose services and .env.",
              file=sys.stderr)
        sys.exit(1)
