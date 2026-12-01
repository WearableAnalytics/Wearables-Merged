"""Open the seeded patient dashboards from a regular browser on loopback."""

import json
import re
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID

HOST = "127.0.0.1"
PORT = 13003
ORIGIN = f"http://{HOST}:{PORT}"
GRAFANA_PROXY = f"http://{HOST}:13002/proxy"
FIXTURE_FROM = datetime.fromisoformat("2026-10-30T10:00:00+00:00")
FIXTURE_TO = datetime.fromisoformat("2026-10-30T11:00:00+00:00")
DASHBOARDS = {
    "/standard": "wearables-health-real",
    "/six-minute": "wearables-six-min",
}
PAGE = b"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>Local patient dashboards</title>
<h1>Local patient dashboards</h1>
<form method="post" target="_blank" rel="noopener">
  <button formaction="/standard">Standard patient dashboard</button>
  <button formaction="/six-minute">Six-minute dashboard</button>
</form>
</html>
"""


class DashboardLauncher(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") != f"{HOST}:{PORT}" or self.path != "/":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self):
        if (
            self.headers.get("Host") != f"{HOST}:{PORT}"
            or self.headers.get("Origin") != ORIGIN
        ):
            self.send_error(403)
            return
        dashboard = DASHBOARDS.get(self.path)
        if dashboard is None:
            self.send_error(404)
            return
        patient, session = self.server.fixture
        query = urlencode(
            {
                "deviceId": patient,
                "dashboardUid": dashboard,
                "from": int(FIXTURE_FROM.timestamp() * 1000),
                "to": int(FIXTURE_TO.timestamp() * 1000),
            }
        )
        self.send_response(303)
        self.send_header(
            "Set-Cookie", f"fixture={session}; Path=/proxy; HttpOnly; SameSite=Strict"
        )
        self.send_header("Location", f"{GRAFANA_PROXY}/embed?{query}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


def main(session_file):
    fixture = json.loads(Path(session_file).read_text())
    session = fixture["session"]
    if not re.fullmatch(r"[0-9a-f]{64}", session):
        raise ValueError("Invalid local Grafana fixture session")
    with HTTPServer((HOST, PORT), DashboardLauncher) as server:
        server.fixture = str(UUID(fixture["patient"])), session
        print(
            f"Open {ORIGIN} for the local patient dashboards. Press Ctrl+C to stop.",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main(sys.argv[1])
