"""Access to the running local platform: credentials, patients and ClickHouse."""

import asyncio
import time
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, uuid5

import aiohttp
import jwt
import orjson
from clickhouse_connect import get_async_client
from clickhouse_connect.driver.asyncclient import AsyncClient

from .operations import Access

GATEWAY, DB_LORD, CLICKHOUSE = "http://localhost", "http://127.0.0.1:8000", "http://127.0.0.1:8123/"
ISSUER = "wearables-bff"
SESSION_SECONDS = 6 * 3600


def sign(claims: Mapping[str, Any], secret: str) -> str:
    """HS256 token as the web backend issues them (tokenService.ts, auth.ts)."""
    now = int(time.time())
    body = {**claims, "iss": ISSUER, "iat": now, "exp": now + SESSION_SECONDS}
    return jwt.encode(body, secret, algorithm="HS256")


async def connect_store(env: Mapping[str, str]) -> AsyncClient:
    """Connect to ClickHouse as its administrator."""
    return await get_async_client(
        host="127.0.0.1",
        username="telemetry_admin",
        password=env["CLICKHOUSE_PASSWORD"],
        # A statement that is given up here would keep running in ClickHouse.
        send_receive_timeout=24 * 3600,
        # Statements that change data are not repeated after reusing a connection that ClickHouse has closed.
        keepalive_timeout=3,
        # ClickHouse runs only one statement at a time per session.
        autogenerate_session_id=False,
    )


class Platform:
    def __init__(self, session: aiohttp.ClientSession, store: AsyncClient, env: Mapping[str, str]) -> None:
        self.session, self.store, self.env = session, store, env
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

    async def rows(self, sql: str, **params: Any) -> list[dict[str, Any]]:
        return list((await self.store.query(sql, params)).named_results())
