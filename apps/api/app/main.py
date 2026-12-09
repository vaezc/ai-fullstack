from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.config import get_settings
from app.db.redis import check_redis_connection, close_redis
from app.db.session import check_db_connection, close_db
from app.observability import RequestTrace, current_trace, record_step, trace_payload
from app.users import router as users_router

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and graceful shutdown."""
    try:
        yield
    finally:
        await close_redis()
        await close_db()


app = FastAPI(
    title="AI Full-Stack API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

app.include_router(users_router)


@app.middleware("http")
async def observe_request(request: Request, call_next):
    trace = RequestTrace()
    token = current_trace.set(trace)
    try:
        record_step("request.received")
        response = await call_next(request)
        response.headers["X-Request-ID"] = trace.request_id
        return response
    finally:
        current_trace.reset(token)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    record_step("validation.failed")
    # Pydantic errors include raw input by default, which can contain passwords.
    errors = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
              for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors, **trace_payload()})


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException):
    record_step("response.error")
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, **trace_payload()},
                        headers=exc.headers)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness check endpoint."""
    return {
        "status": "ok",
        "service": "ai-fullstack-api",
        "env": settings.app_env,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/health/ready")
async def health_ready() -> JSONResponse:
    """Readiness check verifying PostgreSQL and Redis connectivity."""
    db_ok, db_status = await check_db_connection()
    redis_ok, redis_status = await check_redis_connection()
    all_ok = db_ok and redis_ok
    payload = {
        "status": "ok" if all_ok else "degraded",
        "service": "ai-fullstack-api",
        "env": settings.app_env,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "checks": {
            "postgres": db_status,
            "redis": redis_status,
        },
    }
    return JSONResponse(status_code=200 if all_ok else 503, content=payload)
