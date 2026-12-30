import asyncio
import json
from typing import cast
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from starlette.requests import ClientDisconnect, Request
from starlette.types import Receive, Scope, Send

from app.core.error_handlers import validation_error
from app.core.errors import AppError, ErrorCode, error_response
from app.core.json_route import Utf8JsonRequest
from app.core.request_id import RequestIdMiddleware
from app.schemas.auth import CredentialsInput


@pytest.mark.parametrize("seconds", [0, 15])
def test_retry_after(seconds: int) -> None:
    response = error_response(
        "request-id", AppError(ErrorCode.RATE_LIMITED, retry_after=seconds)
    )
    assert response.headers["retry-after"] == str(seconds)


@pytest.mark.parametrize(
    "value", [None, True, False, -1, "10", "0\r\nSet-Cookie: secret"]
)
def test_invalid_retry_delay(value: object) -> None:
    with pytest.raises(ValueError):
        AppError(ErrorCode.RATE_LIMITED, retry_after=cast(int, value))


@pytest.mark.parametrize(
    "code", [code for code in ErrorCode if code != ErrorCode.HTTP_ERROR]
)
def test_public_errors(code: ErrorCode) -> None:
    response = error_response(
        "rid", AppError(code, retry_after=0 if code is ErrorCode.RATE_LIMITED else None)
    )
    assert response.status_code == code.status
    assert json.loads(bytes(response.body)) == {
        "error": {
            "code": code.name,
            "message": code.message,
            "request_id": "rid",
        }
    }


@pytest.mark.parametrize(
    "loc",
    [
        ("body", "secret", "password"),
        ("body", 0, "username"),
        ("body", "extra-secret"),
        ("cookie", "password"),
        ("body",),
        ("body", 7),
    ],
)
def test_unknown_location(loc: tuple[object, ...]) -> None:
    exc = RequestValidationError(
        [
            {
                "loc": loc,
                "type": "value_error",
                "input": "secret",
                "ctx": {"error": "secret"},
                "msg": "secret",
            }
        ],
        body="secret",
    )
    request = Request(
        {"type": "http", "state": {"request_id": "rid", "body_model": CredentialsInput}}
    )
    response = asyncio.run(validation_error(request, exc))
    assert "fields" not in json.loads(bytes(response.body))["error"]
    assert b"secret" not in response.body


def test_disconnect_has_no_http_response() -> None:
    send = AsyncMock()
    app = RequestIdMiddleware(AsyncMock(side_effect=ClientDisconnect))
    asyncio.run(app({"type": "http"}, AsyncMock(), send))
    send.assert_not_awaited()


def test_invalid_delay_configuration() -> None:
    with pytest.raises(ValueError):
        AppError(ErrorCode.RATE_LIMITED)
    with pytest.raises(ValueError):
        AppError(ErrorCode.BAD_REQUEST, retry_after=0)


@pytest.mark.parametrize(
    ("failure", "expect_response"), [(ConnectionResetError, False), (OSError, True)]
)
def test_receive_failure(failure: type[OSError], expect_response: bool) -> None:
    async def read(scope: Scope, receive: Receive, send: Send) -> None:
        await receive()

    send = AsyncMock()
    asyncio.run(
        RequestIdMiddleware(read)(
            {"type": "http"}, AsyncMock(side_effect=failure), send
        )
    )
    if expect_response:
        assert send.await_args_list[0].args[0]["status"] == 500
    else:
        send.assert_not_awaited()


def read_json(body: bytes) -> object:
    receive = AsyncMock(return_value={"type": "http.request", "body": body})
    result = asyncio.run(Utf8JsonRequest({"type": "http"}, receive).json())
    receive.assert_awaited_once()
    return result


@pytest.mark.parametrize(
    "body",
    [
        b"NaN",
        b"Infinity",
        b"-Infinity",
        rb'"\udfff"',
        rb'["\ud800"]',
        rb'{"a":"\ud800","a":1}',
        rb'{"a":1,"a":"\udfff"}',
        rb'{"nested":[[{"\udfff":1}]]}',
        rb'{"a":["\udfff"],"a":[]}',
    ],
)
def test_json_reader_rejects(body: bytes) -> None:
    with pytest.raises(HTTPException) as caught:
        read_json(body)
    assert caught.value.status_code == 422


def test_json_reader_accepts_unicode_and_duplicate_keys() -> None:
    assert read_json(rb'{"a":"\ud83d\ude00","b":1,"b":2}') == {"a": "😀", "b": 2}
    assert read_json('"日本語😀"'.encode()) == "日本語😀"


@pytest.mark.parametrize(
    ("scope_type", "failure"),
    [("http", asyncio.CancelledError), ("lifespan", RuntimeError)],
)
def test_non_http_failures_propagate(
    scope_type: str, failure: type[BaseException]
) -> None:
    send = AsyncMock()
    app = RequestIdMiddleware(AsyncMock(side_effect=failure))
    with pytest.raises(failure):
        asyncio.run(app({"type": scope_type}, AsyncMock(), send))
    send.assert_not_awaited()
