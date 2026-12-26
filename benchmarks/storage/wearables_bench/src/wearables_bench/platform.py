"""Access to the running local platform: credentials, patients and ClickHouse."""

import asyncio
import base64
import hashlib
import hmac
import time
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, uuid5

import aiohttp
import orjson

from .operations import Access

GATEWAY, DB_LORD, CLICKHOUSE = "http://localhost", "http://127.0.0.1:8000", "http://127.0.0.1:8123/"
ISSUER = "wearables-bff"
SESSION_SECONDS = 6 * 3600


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign(claims: Mapping[str, Any], secret: str) -> str:
    """HS256 token as the web backend issues them (tokenService.ts, auth.ts)."""
    now = int(time.time())
    body = {**claims, "iss": ISSUER, "iat": now, "exp": now + SESSION_SECONDS}
    text = f"{_b64(orjson.dumps({'alg': 'HS256', 'typ': 'JWT'}))}.{_b64(orjson.dumps(body))}"
    return f"{text}.{_b64(hmac.new(secret.encode(), text.encode(), hashlib.sha256).digest())}"


class Platform:
    def __init__(self, session: aiohttp.ClientSession, env: Mapping[str, str]) -> None:
        self.session, self.env = session, env
        self.operator = {"X-Legacy-Operator-Token": env["DATABASE_OPERATOR_TOKEN"]}

    async def _json(self, method: str, url: str, headers: Mapping[str, str], body: Any = None) -> Any:
        data = None if body is None else orjson.dumps(body)
        headers = {**headers, "Content-Type": "application/json"}
        async with self.session.request(method, url, headers=headers, data=data) as response:
            text = await response.read()
            if response.status >= 400:
                raise RuntimeError(f"{method} {url}: {response.status} {text[:300].decode(errors='replace')}")
            return orjson.loads(text) if text else None

    async def access(self) -> Access:
        """Sign in as the first administrator, whom the web backend creates at its start."""
        email = self.env["ADMIN_EMAILS"].split(",")[0].strip().lower()
        control = {"X-Control-Service-Token": self.env["CONTROL_WRITE_TOKEN"]}
        page = await self._json("GET", f"{DB_LORD}/control/users?{urlencode({'email': email})}", control)
        user = page["items"][0]
        claims = {
            "type": "web-session",
            "auth_method": "email-link-v1",
            "aud": "wearables-web",
            "sub": user["id"],
            "userId": user["id"],
            "email": user["email"],
            "sessionVersion": user["auth_version"],
        }
        return Access(
            GATEWAY,
            DB_LORD,
            CLICKHOUSE,
            session={"Cookie": f"jwt={sign(claims, self.env['JWT_SECRET'])}"},
            operator=self.operator,
            reader={
                "X-ClickHouse-User": "telemetry_reader",
                "X-ClickHouse-Key": self.env["CLICKHOUSE_DB_LORD_PASSWORD"],
            },
        )

    async def create_patients(self, labels: Sequence[str]) -> list[tuple[str, str]]:
        """Create one patient with one open case per label. Return their (patient, case) ids."""
        limit = asyncio.Semaphore(8)

        async def create(label: str) -> tuple[str, str]:
            async with limit:
                patient = {"charite_id": str(uuid5(NAMESPACE_URL, f"wearables-bench/{label}")), "name": label}
                created = await self._json("POST", f"{DB_LORD}/patients/", self.operator, patient)
                case = {"status": "ONGOING", "patient_id": created["id"]}
                opened = await self._json("POST", f"{DB_LORD}/cases/", self.operator, case)
                return created["id"], opened["id"]

        return list(await asyncio.gather(*(create(label) for label in labels)))

    def upload_headers(self, patient_id: str, case_id: str) -> dict[str, str]:
        claims = {"caseId": case_id, "patientId": patient_id, "type": "case-verification", "sub": case_id}
        token = sign(claims, self.env["JWT_SECRET"])
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    async def receipt(self, acceptance_id: str, headers: Mapping[str, str]) -> dict[str, Any]:
        return await self._json("GET", f"{GATEWAY}/import/ingest/{acceptance_id}", headers)

    async def clickhouse(self, sql: str, data: bytes | None = None, **params: Any) -> list[dict[str, Any]]:
        """Run a statement as the store's administrator and return its rows."""
        values = {f"param_{key}": str(value) for key, value in params.items()}
        values |= {"default_format": "JSONEachRow", "output_format_json_quote_64bit_integers": "0"}
        if data is not None:
            values["query"] = sql
        headers = {"X-ClickHouse-User": "telemetry_admin", "X-ClickHouse-Key": self.env["CLICKHOUSE_PASSWORD"]}
        body = sql.encode() if data is None else data
        # Without a read timeout: a statement that is given up here would keep running in ClickHouse.
        timeout = aiohttp.ClientTimeout(total=None)
        async with self.session.post(
            CLICKHOUSE, params=values, headers=headers, data=body, timeout=timeout
        ) as response:
            text = await response.read()
            if response.status >= 400 or b"DB::Exception" in text[-2000:]:
                raise RuntimeError(f"ClickHouse: {text[-1500:].decode(errors='replace')}\n{sql[:300]}")
            return [orjson.loads(line) for line in text.splitlines() if line]
