from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import iter_route_contexts
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse
from starlette.routing import Match

from app.core.errors import AppError, ErrorCode, error_response, render_error
from app.schemas.auth import CredentialsInput
from app.schemas.todo import TodoCreateInput, TodoPatchInput

# Look up the complete location and a known error type. Never publish loc,
# msg, input, ctx, or body, even when Pydantic wraps an entire credentials dict.
_FIELD_LABELS = {
    ("body", "username"): "ユーザー名",
    ("body", "password"): "パスワード",
    ("body", "title"): "タイトル",
    ("body", "description"): "詳細説明",
    ("body", "status"): "ステータス",
}
_FIELD_ERRORS = {"value_error", "string_type", "string_unicode", "literal_error"}
_PUBLIC_FIELDS: dict[type, set[str]] = {
    CredentialsInput: {"username", "password"},
    TodoCreateInput: {"title", "description"},
    TodoPatchInput: {"title", "description", "status"},
}

_HTTP_CODES = {
    code.status: code
    for code in (
        ErrorCode.BAD_REQUEST,
        ErrorCode.UNAUTHENTICATED,
        ErrorCode.FORBIDDEN,
        ErrorCode.NOT_FOUND,
        ErrorCode.METHOD_NOT_ALLOWED,
        ErrorCode.REQUEST_TOO_LARGE,
        ErrorCode.UNSUPPORTED_MEDIA_TYPE,
        ErrorCode.VALIDATION_ERROR,
        ErrorCode.INTERNAL_ERROR,
        ErrorCode.SERVICE_UNAVAILABLE,
    )
}


async def validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    fields = {}
    model = getattr(request.state, "body_model", None)
    allowed = _PUBLIC_FIELDS.get(model, set()) if isinstance(model, type) else set()
    for error in exc.errors():
        location = error.get("loc")
        if not isinstance(location, (tuple, list)) or len(location) != 2:
            continue
        for key, label in _FIELD_LABELS.items():
            if key[1] in allowed and tuple(location) == key:
                if error.get("type") == "missing":
                    fields[key[1]] = f"{label}を入力してください。"
                elif error.get("type") in _FIELD_ERRORS:
                    fields[key[1]] = f"{label}を確認してください。"
                break
    return render_error(
        request.state.request_id, ErrorCode.VALIDATION_ERROR, 422, fields=fields
    )


async def http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    if isinstance(exc.__cause__, ClientDisconnect):
        raise exc.__cause__
    status = exc.status_code
    if status == 429:
        # Only the producer of a rate-limit decision can specify its delay.
        # A missing or invalid delay reaches the safe, logged 500 boundary.
        limit = AppError(
            ErrorCode.RATE_LIMITED,
            retry_after=getattr(request.state, "retry_after", None),
        )
        return error_response(request.state.request_id, limit)
    allow = None
    if status == 405:
        # Separate registrations for one path can yield only the first route's
        # Allow in Starlette. Collect methods from all matching registrations;
        # effective route contexts also account for included router prefixes.
        app: FastAPI = request.app
        allowed: set[str] = set()
        for route in iter_route_contexts(app.routes):
            if route.methods and route.matches(request.scope)[0] != Match.NONE:
                allowed.update(route.methods)
        allow = ", ".join(sorted(allowed))
    return render_error(
        request.state.request_id,
        _HTTP_CODES.get(status, ErrorCode.HTTP_ERROR),
        status,
        allow=allow,
    )


async def application_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return error_response(request.state.request_id, exc)
