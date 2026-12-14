import httpx
import pytest
from fastapi.testclient import TestClient

from src.app.db_lord_api import DbLordApi
from src.app.main import app, get_db_lord_api


@pytest.mark.parametrize("upstream,expected", [(204, 200), (401, 503), (503, 503), (200, 503), (None, 503)])
def test_readiness_checks_the_authenticated_route_without_reading_patient_data(upstream, expected):
    def handle(request):
        assert request.method == "HEAD"
        assert request.url.path == "/telemetry/ready"
        assert not request.url.query
        assert request.headers["X-Legacy-Operator-Token"] == "synthetic-operator"
        if upstream is None:
            raise httpx.ConnectError("unavailable")
        return httpx.Response(upstream)

    async def api():
        async with httpx.AsyncClient(
            base_url="http://db-lord", headers={"X-Legacy-Operator-Token": "synthetic-operator"},
            transport=httpx.MockTransport(handle),
        ) as client:
            yield DbLordApi(client)

    app.dependency_overrides[get_db_lord_api] = api
    try:
        client = TestClient(app)
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == expected
    finally:
        del app.dependency_overrides[get_db_lord_api]
