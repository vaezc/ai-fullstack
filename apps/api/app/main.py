from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core.config import get_settings, validate_security_settings
from app.core.observability import RequestTrace, current_trace, record_step, trace_payload
from app.db.redis import close_redis
from app.db.session import close_db
from app.routers.agent import agent_router, memories_router
from app.routers.auth import router as auth_router
from app.routers.chat import router as chat_router
from app.routers.documents import router as documents_router
from app.routers.health import router as health_router
from app.routers.mcp import router as mcp_router
from app.routers.tickets import router as tickets_router
from app.routers.usage import router as usage_router
from app.routers.users import router as users_router

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and graceful shutdown."""
    validate_security_settings(get_settings())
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
    expose_headers=[
        "X-Request-ID",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "Retry-After",
    ],
)

app.include_router(health_router)
app.include_router(users_router)
app.include_router(auth_router)
app.include_router(usage_router)
app.include_router(chat_router)
app.include_router(documents_router)
app.include_router(memories_router)
app.include_router(agent_router)
app.include_router(tickets_router)
app.include_router(mcp_router)


@app.middleware("http")
async def observe_request(request: Request, call_next):
    trace = RequestTrace()
    token = current_trace.set(trace)
    try:
        record_step("request.received")
        response = await call_next(request)
        rate_headers = getattr(request.state, "rate_limit_headers", None)
        if isinstance(rate_headers, dict):
            for header_name, header_value in rate_headers.items():
                response.headers.setdefault(header_name, header_value)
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
