import json
import re
from collections.abc import Callable, Coroutine, Iterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute

from app.core.errors import ErrorEnvelope

_SURROGATE = re.compile(r"[\ud800-\udfff]")


def json_router(*, prefix: str = "") -> APIRouter:
    """JSON API routes share the UTF-8 reader and the documented 422 response."""
    return APIRouter(
        prefix=prefix, route_class=JsonRoute, responses={422: {"model": ErrorEnvelope}}
    )


def reject_non_json_number(value: str) -> None:
    raise HTTPException(status_code=422)


def validate_json_text(value: object) -> None:
    # json.loads combines valid surrogate pairs. Any remaining surrogate is
    # invalid. Nested objects have already passed through checked_object.
    # Keep one iterator per open array, without copying wide arrays.
    stack: list[Iterator[object]] = [iter((value,))]
    while stack:
        for item in stack[-1]:
            if isinstance(item, str) and _SURROGATE.search(item):
                raise HTTPException(status_code=422)
            if isinstance(item, list):
                stack.append(iter(item))
                break
        else:
            stack.pop()


def checked_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    for key, value in pairs:
        validate_json_text(key)
        validate_json_text(value)
    return dict(pairs)


class Utf8JsonRequest(Request):
    async def json(self) -> object:
        if not hasattr(self, "_json"):
            try:
                # json.loads(bytes) also accepts UTF-16/32. Decode once at the
                # JSON reader, using the same cached body FastAPI already read.
                content = (await self.body()).decode("utf-8")
            except UnicodeDecodeError:
                raise HTTPException(status_code=422) from None
            value = json.loads(
                content,
                parse_constant=reject_non_json_number,
                object_pairs_hook=checked_object,
            )
            validate_json_text(value)
            self._json = value
        return self._json


class JsonRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()
        if self.body_field is None:
            return handler
        body_model = self.body_field.field_info.annotation

        async def read_json(request: Request) -> Response:
            request.state.body_model = body_model
            return await handler(Utf8JsonRequest(request.scope, request.receive))

        return read_json
