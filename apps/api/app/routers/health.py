from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.db.redis import check_redis_connection
from app.db.session import check_db_connection

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness check endpoint."""
    settings = get_settings()
    return {
        "status": "ok",
        "service": "ai-fullstack-api",
        "env": settings.app_env,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/health/ready")
async def health_ready() -> JSONResponse:
    """Readiness check verifying PostgreSQL and Redis connectivity."""
    settings = get_settings()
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
