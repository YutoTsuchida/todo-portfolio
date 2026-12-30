"""REQ-NF-006, REQ-SEC-004/010, REQ-T-002: verify the public HTTP boundary."""

import asyncio
import json
import logging
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Annotated, Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import Field
from sqlalchemy import Engine
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

from app.core.errors import AppError, ErrorCode, ErrorDetail, ErrorEnvelope
from app.core.json_route import Utf8JsonRequest, json_router
from app.main import create_app
from app.schemas.auth import CredentialsInput
from app.schemas.todo import TodoCreateInput, TodoPatchInput

INVALID_PASSWORD = "dummy-short"
VALID_PASSWORD = "dummy-private-valid"
PRIVATE_DETAIL = "dummy-sql-connection-detail"


def make_test_app() -> FastAPI:
    app = create_app(Mock(spec=Engine))
    inputs = json_router()

    @inputs.post("/credentials")
    def credentials(data: CredentialsInput) -> bool:
        return True

    @inputs.post("/todo")
    def todo(data: TodoCreateInput) -> bool:
        return True

    @inputs.patch("/todo")
    def patch(data: TodoPatchInput) -> bool:
        return True

    @app.get("/broken")
    def broken() -> None:
        raise RuntimeError(PRIVATE_DETAIL)

    @app.get("/bad-output", response_model=int)
    def bad_output() -> str:
        return PRIVATE_DETAIL

    @app.get("/late")
    def late() -> Response:
        return Response(background=BackgroundTask(broken))

    @app.get("/partial")
    def partial() -> StreamingResponse:
        def chunks() -> Iterator[bytes]:
            yield b"partial"
            raise RuntimeError(PRIVATE_DETAIL)

        return StreamingResponse(chunks(), headers={"Content-Length": "50"})

    @inputs.post("/field")
    def create_field(data: TodoCreateInput) -> None:
        raise RequestValidationError(
            [{"loc": ("body", "status"), "type": "literal_error"}]
        )

    @inputs.patch("/field")
    def update_field(data: TodoPatchInput) -> None:
        raise RequestValidationError(
            [{"loc": ("body", "status"), "type": "literal_error"}]
        )

    @app.get("/http-limit")
    def http_limit(request: Request) -> None:
        request.state.retry_after = 17
        raise HTTPException(429, headers={"Retry-After": PRIVATE_DETAIL})

    @app.get("/missing-delay")
    def missing_delay() -> None:
        raise HTTPException(429)

    @app.get("/invalid-delay")
    def invalid_delay(request: Request) -> None:
        request.state.retry_after = True
        raise HTTPException(429, headers={"Retry-After": "12"})

    @app.get("/framework/{status}", responses={422: {"model": ErrorEnvelope}})
    def framework(status: int) -> None:
        raise HTTPException(
            status,
            detail={"secret": PRIVATE_DETAIL},
            headers={"Set-Cookie": PRIVATE_DETAIL, "Retry-After": PRIVATE_DETAIL},
        )

    @app.get("/limited")
    def limited() -> None:
        raise AppError(ErrorCode.RATE_LIMITED, retry_after=0)

    router = APIRouter()

    @inputs.get("/query")
    def query(count: int) -> int:
        return count

    @router.api_route(
        "/multi", methods=["GET", "PATCH", "PROPFIND"], include_in_schema=False
    )
    def multi() -> None:
        pass

    @router.post("/multi")
    def post_multi() -> None:
        pass

    app.include_router(router)
    app.include_router(inputs)
    return app


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> Iterator[TestClient]:
    # Alembic fileConfig in the integration suite disables existing loggers.
    # Production runs migrations in a different process.
    monkeypatch.setattr(logging.getLogger("app.core.request_id"), "disabled", False)
    caplog.set_level(logging.DEBUG, logger="app")
    with TestClient(make_test_app()) as client:
        yield client


def test_openapi_error_model(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert_validation_contract(spec)
    responses = spec["paths"]["/credentials"]["post"]["responses"]
    schema = responses["422"]["content"]["application/json"]["schema"]
    definitions = spec["components"]["schemas"]
    envelope = definitions[schema["$ref"].split("/")[-1]]
    detail = definitions[envelope["properties"]["error"]["$ref"].split("/")[-1]]
    assert envelope["required"] == ["error"]
    assert set(detail["required"]) == {"code", "message", "request_id"}
    assert detail["properties"]["fields"]["additionalProperties"]["type"] == "string"
    assert "422" not in spec["paths"]["/health/ready"]["get"]["responses"]
    for path in ("/query", "/framework/{status}"):
        assert (
            spec["paths"][path]["get"]["responses"]["422"]["content"][
                "application/json"
            ]["schema"]
            == schema
        )
    for path in ("/query?count=bad", "/framework/bad"):
        assert client.get(path).json()["error"]["code"] == "VALIDATION_ERROR"


def test_production_openapi_has_no_default_validation_errors() -> None:
    assert_validation_contract(create_app(Mock(spec=Engine)).openapi())


def assert_validation_contract(spec: dict[str, Any]) -> None:
    # Keep the public contract independent of the types that generate OpenAPI.
    expected = {
        "title": "ErrorEnvelope",
        "type": "object",
        "required": ["error"],
        "properties": {"error": {"$ref": "#/components/schemas/ErrorDetail"}},
    }
    expected_detail = {
        "title": "ErrorDetail",
        "type": "object",
        "required": ["code", "message", "request_id"],
        "properties": {
            "code": {"title": "Code", "type": "string"},
            "message": {"title": "Message", "type": "string"},
            "request_id": {"title": "Request Id", "type": "string"},
            "fields": {
                "title": "Fields",
                "type": "object",
                "additionalProperties": {"type": "string"},
            },
        },
    }
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            if method not in {
                "get",
                "post",
                "put",
                "patch",
                "delete",
                "options",
                "head",
                "trace",
            }:
                continue
            responses = operation.get("responses", {})
            if path in {"/health/live", "/health/ready"}:
                assert "422" not in responses, (method, path)
            parameters = operations.get("parameters", []) + operation.get(
                "parameters", []
            )
            if not (parameters or "requestBody" in operation or "422" in responses):
                continue
            assert "422" in responses, (method, path)
            content = responses["422"].get("content", {})
            assert content.get("application/json", {}).get("schema") == {
                "$ref": "#/components/schemas/ErrorEnvelope"
            }, (method, path)
            definitions = spec.get("components", {}).get("schemas", {})
            assert definitions.get("ErrorEnvelope") == expected, (method, path)
            assert definitions.get("ErrorDetail") == expected_detail, (method, path)


@pytest.mark.parametrize(
    "case", ["default", "string", "inline", "missing", "envelope", "detail"]
)
def test_openapi_rejects_wrong_contract(case: str) -> None:
    app = FastAPI()
    responses: dict[int | str, dict[str, Any]] = {422: {"model": ErrorEnvelope}}
    if case == "default":
        responses = {}
    elif case == "string":
        responses = {422: {"model": str}}
    elif case == "inline":
        responses = {
            422: {"content": {"application/json": {"schema": {"type": "integer"}}}}
        }

    @app.get("/probe", responses=responses)
    def probe(count: int) -> int:
        return count

    spec = app.openapi()
    if case == "missing":
        del spec["paths"]["/probe"]["get"]["responses"]["422"]
    elif case == "envelope":
        spec["components"]["schemas"]["ErrorEnvelope"]["required"] = []
    elif case == "detail":
        spec["components"]["schemas"]["ErrorDetail"]["properties"]["message"][
            "type"
        ] = "integer"
    with pytest.raises(AssertionError):
        assert_validation_contract(spec)


def test_openapi_rejects_request_id_longer_than_real_uuid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Build a fresh app (and its OpenAPI cache) within the temporary mutation.
    with monkeypatch.context() as patch:
        patch.setitem(
            ErrorDetail.__annotations__,
            "request_id",
            Annotated[str, Field(min_length=100)],
        )
        with TestClient(make_test_app()) as client:
            spec = client.get("/openapi.json").json()
            response = client.get("/query?count=bad")
        declared = spec["components"]["schemas"]["ErrorDetail"]["properties"][
            "request_id"
        ]
        assert declared["minLength"] == 100
        assert response.status_code == 422
        rid = response.json()["error"]["request_id"]
        assert rid == response.headers["x-request-id"]
        assert len(rid) == 36 and UUID(rid).version == 4
        with pytest.raises(AssertionError):
            assert_validation_contract(spec)


@pytest.fixture(scope="module")
def deep_array_depth() -> int:
    # Exercise Python traversal near its recursion budget, within the separate
    # capacity of this interpreter's standard JSON decoder.
    depth = sys.getrecursionlimit() + 32
    while True:
        try:
            json.loads(b"[" * depth + b"0" + b"]" * depth)
            return depth
        except RecursionError:
            depth //= 2


def test_deep_json_reader(deep_array_depth: int) -> None:
    body = b"[" * deep_array_depth + rb'"\ud83d\ude00"' + b"]" * deep_array_depth
    receive = AsyncMock(return_value={"type": "http.request", "body": body})
    value = asyncio.run(Utf8JsonRequest({"type": "http"}, receive).json())
    for _ in range(deep_array_depth):
        assert isinstance(value, list) and len(value) == 1
        value = value[0]
    assert value == "😀"
    receive.assert_awaited_once()


@pytest.mark.parametrize(
    ("leaf", "overwritten", "status"),
    [
        (b'"ok"', True, 200),
        (rb'"\ud800"', False, 422),
        (rb'"\udfff"', True, 422),
    ],
)
def test_deep_title(
    client: TestClient,
    deep_array_depth: int,
    leaf: bytes,
    overwritten: bool,
    status: int,
) -> None:
    array = b"[" * deep_array_depth + leaf + b"]" * deep_array_depth
    body = b'{"title":' + array + (b',"title":"ok"}' if overwritten else b"}")
    json.loads(body)
    response = client.post(
        "/todo", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == status
    if status == 422:
        error = response.json()["error"]
        assert error["code"] == "VALIDATION_ERROR"
        # The reader rejected the surrogate before title type validation.
        assert "fields" not in error
        assert error["request_id"] == response.headers["x-request-id"]


@pytest.mark.parametrize(
    ("length", "status"), [(11, 422), (12, 200), (128, 200), (129, 422)]
)
def test_password_limits(client: TestClient, length: int, status: int) -> None:
    response = client.post(
        "/credentials", json={"username": "alice", "password": "界" * length}
    )
    assert response.status_code == status


@pytest.mark.parametrize(
    ("payload", "field", "message"),
    [
        (
            {"username": "alice", "password": INVALID_PASSWORD},
            "password",
            "パスワードを確認してください。",
        ),
        ({"password": VALID_PASSWORD}, "username", "ユーザー名を入力してください。"),
    ],
)
def test_private_credentials(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
    payload: dict[str, str],
    field: str,
    message: str,
) -> None:
    response = client.post(
        "/credentials",
        json=payload,
        headers={
            "Cookie": "sid=dummy-session",
            "X-CSRF-Token": "dummy-csrf",
            "X-Request-ID": "dummy-client-id",
        },
    )
    rid = response.headers["x-request-id"]
    assert UUID(rid).version == 4
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "error": {
            "code": "VALIDATION_ERROR",
            "message": "入力内容を確認してください。",
            "request_id": rid,
            "fields": {field: message},
        }
    }
    observed = (
        response.text
        + str(response.headers)
        + repr([record.__dict__ for record in caplog.records])
    )
    for secret in (
        payload["password"],
        "dummy-session",
        "dummy-csrf",
        "dummy-client-id",
    ):
        assert secret not in observed


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b'{"title":"\\ud800","title":"ok"}',
        b'{"title":"\xff"}',
        b'{"title":"\\ud800"}',
        b'{"title":"\\udfff"}',
        b'{"title":"ok","\\ud800":1}',
        b'{"title":"a\\u0000"}',
        b'{"title":"\\n"}',
        b'{"title":" "}',
        b'{"title":"ok","description":"a\\u0000"}',
        b'{"title":"ok","description":null}',
        b'{"title":"ok","status":"completed"}',
        b'{"title":"ok","dummy-field":{"password":1}}',
        b'{"title":"ok","dummy-field":NaN}',
        '{"title":"ok"}'.encode("utf-16"),
    ],
)
def test_invalid_json_input(client: TestClient, body: bytes) -> None:
    response = client.post(
        "/todo", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert set(error.get("fields", {})) <= {"title", "description"}
    assert error["request_id"] == response.headers["x-request-id"]
    assert "dummy-field" not in response.text


def test_valid_unicode_and_empty_patch(client: TestClient) -> None:
    assert (
        client.post(
            "/todo",
            content=b'{"title":"\\ud83d\\ude00","description":""}',
            headers={"Content-Type": "application/json"},
        ).status_code
        == 200
    )
    response = client.patch("/todo", json={})
    assert response.status_code == 422
    assert "fields" not in response.json()["error"]


def test_extra_field_hides_todo_and_headers(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    payload = {
        "title": "dummy-private-title",
        "description": "dummy-private-description",
        "dummy-unknown-field": {"password": VALID_PASSWORD},
    }
    response = client.post(
        "/todo",
        json=payload,
        headers={
            "Cookie": "sid=dummy-session-value",
            "X-CSRF-Token": "dummy-token-value",
        },
    )
    assert response.status_code == 422
    assert "fields" not in response.json()["error"]
    observed = (
        response.text
        + str(response.headers)
        + repr([r.__dict__ for r in caplog.records])
    )
    for marker in (
        "dummy-private-title",
        "dummy-private-description",
        "dummy-unknown-field",
        VALID_PASSWORD,
        "dummy-session-value",
        "dummy-token-value",
    ):
        assert marker not in observed


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("/missing", 404, "NOT_FOUND"),
        ("/framework/400", 400, "BAD_REQUEST"),
        ("/framework/403", 403, "FORBIDDEN"),
        ("/framework/409", 409, "HTTP_ERROR"),
        ("/framework/429", 500, "INTERNAL_ERROR"),
        ("/missing-delay", 500, "INTERNAL_ERROR"),
        ("/invalid-delay", 500, "INTERNAL_ERROR"),
        ("/http-limit", 429, "RATE_LIMITED"),
        ("/limited", 429, "RATE_LIMITED"),
        ("/broken", 500, "INTERNAL_ERROR"),
        ("/bad-output", 500, "INTERNAL_ERROR"),
    ],
)
def test_error_paths(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
    path: str,
    status: int,
    code: str,
) -> None:
    response = client.get(path)
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"request_id", "message", "code"}
    assert error["code"] == code
    assert response.headers["x-request-id"] == error["request_id"]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers.get("retry-after") == {
        "/limited": "0",
        "/http-limit": "17",
    }.get(path)
    assert PRIVATE_DETAIL not in response.text + str(response.headers) + caplog.text
    if status == 500:
        (record,) = [r for r in caplog.records if r.name == "app.core.request_id"]
        assert record.getMessage() == "INTERNAL_ERROR request_id=" + error["request_id"]
        assert record.exc_info is None


def test_multiple_methods_and_headers(client: TestClient) -> None:
    response = client.delete(
        "/multi", headers=[("X-Request-ID", "first"), ("X-Request-ID", "second")]
    )
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert set(response.headers["allow"].split(", ")) == {
        "GET",
        "POST",
        "PATCH",
        "PROPFIND",
    }
    assert len(response.headers.get_list("x-request-id")) == 1
    assert UUID(response.headers["x-request-id"]).version == 4
    assert client.post("/health/live").headers["allow"] == "GET"


def test_operation_fields(client: TestClient) -> None:
    create = client.post("/field", json={"title": "ok"})
    update = client.patch("/field", json={"title": "ok"})
    assert create.status_code == update.status_code == 422
    assert "fields" not in create.json()["error"]
    assert update.json()["error"]["fields"] == {
        "status": "ステータスを確認してください。"
    }


def test_late_failure(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    response = client.get("/late")
    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["x-request-id"] in caplog.text
    assert PRIVATE_DETAIL not in caplog.text


@pytest.mark.parametrize("reset", [False, True])
def test_disconnect_during_json_body(reset: bool) -> None:
    receive = AsyncMock(
        return_value={"type": "http.disconnect"},
        side_effect=ConnectionResetError if reset else None,
    )
    send = AsyncMock()
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/todo",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    asyncio.run(make_test_app()(scope, receive, send))
    receive.assert_awaited_once()
    send.assert_not_awaited()


def test_concurrent_requests() -> None:
    app = make_test_app()
    barrier = Barrier(2)
    seen: dict[bool, str] = {}

    @app.get("/overlap/{fail}")
    def overlap(request: Request, fail: bool) -> str:
        seen[fail] = request.state.request_id
        barrier.wait(timeout=5)
        if fail:
            raise RuntimeError(PRIVATE_DETAIL)
        return str(request.state.request_id)

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        ok, failed = pool.map(client.get, ["/overlap/false", "/overlap/true"])
    assert seen[False] != seen[True]
    assert ok.json() == ok.headers["x-request-id"] == seen[False]
    assert (
        failed.json()["error"]["request_id"]
        == failed.headers["x-request-id"]
        == seen[True]
    )
