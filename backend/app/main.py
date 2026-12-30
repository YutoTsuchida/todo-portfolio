from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy import Engine
from starlette.exceptions import HTTPException

from app.core.config import database_url
from app.core.error_handlers import application_error, http_error, validation_error
from app.core.errors import AppError
from app.core.json_route import JsonRoute
from app.core.request_id import RequestIdMiddleware
from app.db.connection import build_engine, is_database_ready
from app.routers.health import health_router


def create_app(engine: Engine | None = None) -> FastAPI:
    database = engine if engine is not None else build_engine(database_url())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            database.dispose()

    app = FastAPI(lifespan=lifespan)
    app.router.route_class = JsonRoute
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(AppError, application_error)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(health_router(lambda: is_database_ready(database)))
    return app
