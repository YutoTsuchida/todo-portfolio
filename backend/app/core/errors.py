from enum import Enum
from typing import NotRequired, TypedDict

from starlette.responses import JSONResponse


class ErrorDetail(TypedDict):
    code: str
    message: str
    request_id: str
    fields: NotRequired[dict[str, str]]


class ErrorEnvelope(TypedDict):
    error: ErrorDetail


class ErrorCode(Enum):
    """DESIGN §15: only these public messages may enter an error response."""

    BAD_REQUEST = 400, "リクエストを確認してください。"
    UNAUTHENTICATED = 401, "ログインしてください。"
    INVALID_CREDENTIALS = 401, "ユーザー名またはパスワードを確認してください。"
    FORBIDDEN = 403, "この操作は許可されていません。"
    REQUEST_ORIGIN_REJECTED = 403, "リクエスト元を確認できません。"
    CSRF_INVALID = 403, "リクエストの安全性を確認できません。"
    NOT_FOUND = 404, "指定されたページが見つかりません。"
    TODO_NOT_FOUND = 404, "指定されたTodoが見つかりません。"
    METHOD_NOT_ALLOWED = 405, "このメソッドは使用できません。"
    USERNAME_TAKEN = 409, "このユーザー名は使用できません。"
    REQUEST_TOO_LARGE = 413, "送信内容が大きすぎます。"
    UNSUPPORTED_MEDIA_TYPE = 415, "送信形式を確認してください。"
    VALIDATION_ERROR = 422, "入力内容を確認してください。"
    RATE_LIMITED = 429, "時間をおいてから再度お試しください。"
    INTERNAL_ERROR = 500, "サーバーでエラーが発生しました。"
    SERVICE_UNAVAILABLE = 503, "現在サービスを利用できません。"
    HTTP_ERROR = 0, "リクエストを処理できませんでした。"

    def __init__(self, status: int, message: str) -> None:
        self.status = status
        self.message = message


def validate_retry_delay(status: int, seconds: int | None) -> None:
    if status == 429:
        if type(seconds) is not int or seconds < 0:
            raise ValueError("RATE_LIMITED requires non-negative integer seconds")
    elif seconds is not None:
        raise ValueError("Retry delay is only valid for RATE_LIMITED")


class AppError(Exception):
    def __init__(self, code: ErrorCode, *, retry_after: int | None = None) -> None:
        if code is ErrorCode.HTTP_ERROR:
            raise ValueError("HTTP_ERROR requires an HTTP status")
        validate_retry_delay(code.status, retry_after)
        super().__init__(code.name)
        self.code = code
        self.retry_after = retry_after


def error_response(request_id: str, error: AppError) -> JSONResponse:
    return render_error(
        request_id, error.code, error.code.status, retry_after=error.retry_after
    )


def render_error(
    request_id: str,
    code: ErrorCode,
    status: int,
    *,
    fields: dict[str, str] | None = None,
    allow: str | None = None,
    retry_after: int | None = None,
) -> JSONResponse:
    validate_retry_delay(status, retry_after)
    headers = {"Cache-Control": "no-store"}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    if allow is not None:
        headers["Allow"] = allow
    detail: ErrorDetail = {
        "code": code.name,
        "message": code.message,
        "request_id": request_id,
    }
    if fields:
        detail["fields"] = fields
    return JSONResponse(
        ErrorEnvelope(error=detail),
        status_code=status,
        headers=headers,
    )
