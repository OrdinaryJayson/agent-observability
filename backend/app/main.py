from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from sqlalchemy import text

from app.api.routes import router
from app.api.v1 import router as v1_router
from app.api.v2 import router as v2_router
from app.api.v2_analytics import router as v2_analytics_router
from app.api.v2_database import router as v2_database_router
from app.api.v2_search import router as v2_search_router
from app.api.v2_lab import router as v2_lab_router
from app.api.v3_impact import router as v3_impact_router
from app.api.regression import router as regression_router
from app.core.config import cors_origins
from app.core.database import get_engine
from app.core.errors import AppError
from app.models.tables import tables
from app.repositories.execution import fail_running
from app.schemas.api import ErrorResponse


@asynccontextmanager
async def lifespan(app: FastAPI):
    tables()  # Fail fast if migrations were not run.
    with get_engine().begin() as conn:
        fail_running(conn, "Backend restarted before trace persistence")
    yield
    get_engine().dispose()


app = FastAPI(
    title="Agent Observability",
    version="1.0.0",
    lifespan=lifespan,
    responses={code: {"model": ErrorResponse} for code in (404, 409, 422, 500, 504)},
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type", "Idempotency-Key", "If-Match", "Last-Event-ID"],
)


def error(status, code, message, details=None):
    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or {},
            }
        },
    )


@app.exception_handler(AppError)
async def app_error(request: Request, exc: AppError):
    return error(exc.status, exc.code, exc.message, exc.details)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Do not reflect the original request body (possibly credentials) in errors.
    return error(
        422,
        "VALIDATION_ERROR",
        "Request validation failed",
        {
            "fields": [
                {"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()
            ],
        },
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return error(
        exc.status_code,
        "RESOURCE_NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR",
        "Request could not be processed",
    )


@app.exception_handler(Exception)
async def internal_error(request: Request, exc: Exception):
    return error(500, "INTERNAL_ERROR", "Internal server error")


@app.get("/health", tags=["operations"])
def health():
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


app.include_router(router)
app.include_router(v1_router)
app.include_router(v2_router)
app.include_router(v2_analytics_router)

app.include_router(v2_search_router)
app.include_router(v2_database_router)
app.include_router(v2_lab_router)
app.include_router(v3_impact_router)
app.include_router(regression_router)
