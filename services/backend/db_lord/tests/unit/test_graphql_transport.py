import asyncio
from typing import Any, cast

from fastapi import FastAPI
from starlette.testclient import TestClient

from app.api.dependencies import get_graphql_context
from app.api.routers.graphql import WearablesGraphQLRouter
from app.graphql.context import GraphQLContext
from app.graphql.dataloaders import Loaders
from app.graphql.schema import schema


class _SessionScopeStub:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, _exc_type, _exc, _tb) -> bool:
        return False


class _SessionFactoryStub:
    def __call__(self) -> _SessionScopeStub:
        return _SessionScopeStub()


async def _graphql_context_override() -> GraphQLContext:
    db_semaphore = asyncio.Semaphore(2)
    session_factory = cast(Any, _SessionFactoryStub())
    return GraphQLContext(
        session_factory=session_factory,
        db_semaphore=db_semaphore,
        loaders=Loaders(session_factory, db_semaphore),
        telemetry_service=cast(Any, None),
    )


def _build_graphql_test_app(*, allow_queries_via_get: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(
        WearablesGraphQLRouter(schema, context_getter=get_graphql_context, allow_queries_via_get=allow_queries_via_get),
        prefix="/graphql",
    )
    app.dependency_overrides[get_graphql_context] = _graphql_context_override
    return app


def test_graphql_http_transport_post_success() -> None:
    app = _build_graphql_test_app()

    with TestClient(app) as client:
        response = client.post("/graphql", json={"query": "query { __typename }"})

    assert response.status_code == 200
    assert response.json() == {"data": {"__typename": "Query"}}


def test_graphql_http_transport_post_graphql_error_payload() -> None:
    app = _build_graphql_test_app()

    with TestClient(app) as client:
        response = client.post("/graphql", json={"query": "query { unknownField }"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["data"] is None
    assert payload["errors"]


def test_graphql_http_get_query_disabled() -> None:
    app = _build_graphql_test_app(allow_queries_via_get=False)

    with TestClient(app) as client:
        response = client.get("/graphql", params={"query": "query { __typename }"})

    assert response.status_code >= 400
    assert response.status_code != 200
