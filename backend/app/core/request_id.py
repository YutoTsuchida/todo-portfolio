import logging
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import AppError, ErrorCode, error_response

logger = logging.getLogger(__name__)


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = False

        async def receive_from_client() -> Message:
            try:
                return await receive()
            except (
                ConnectionResetError,
                ConnectionAbortedError,
                BrokenPipeError,
            ) as exc:
                raise ClientDisconnect from exc

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
                started = True
            try:
                await send(message)
            except OSError as exc:
                # ASGI servers can signal a closed connection through send().
                raise ClientDisconnect from exc

        try:
            await self.app(scope, receive_from_client, send_with_id)
        except ClientDisconnect:
            return
        except Exception:
            logger.error("INTERNAL_ERROR request_id=%s", request_id)
            if not started:
                response = error_response(
                    request_id, AppError(ErrorCode.INTERNAL_ERROR)
                )
                try:
                    await response(scope, receive, send_with_id)
                except ClientDisconnect:
                    return
            # After response.start the status is committed. Returning lets the
            # server close an incomplete response without logging the exception.
