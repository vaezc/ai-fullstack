import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, Response
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.observability import record_step
from app.db.redis import get_redis

logger = logging.getLogger("uvicorn.error")

RATE_LIMIT_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
  redis.call("EXPIRE", KEYS[1], ARGV[1])
end
local ttl = redis.call("TTL", KEYS[1])
if ttl < 0 then
  redis.call("EXPIRE", KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""


async def check_rate_limit(
    scope: str,
    identifier: str,
    limit: int,
    window_seconds: int,
) -> tuple[bool, int, int, int]:
    """Increment the fixed-window counter in Redis and return (allowed, count, remaining, retry_after)."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return True, 0, limit, window_seconds

    key = f"rate_limit:{scope}:{identifier}"
    try:
        client = get_redis()
        raw_count, raw_ttl = await client.eval(
            RATE_LIMIT_LUA,
            1,
            key,
            str(window_seconds),
        )
        count = int(raw_count)
        ttl = max(1, int(raw_ttl))
    except (RedisError, OSError) as exc:
        logger.warning(
            "Rate limiter bypassed (fail-open) scope=%s error=%s",
            scope,
            exc.__class__.__name__,
        )
        record_step(
            "rate_limit.bypassed",
            statement=f"scope={scope} reason={exc.__class__.__name__}",
        )
        return True, 0, limit, window_seconds

    allowed = count <= limit
    remaining = max(0, limit - count)
    record_step(
        "rate_limit.checked",
        statement=f"scope={scope} count={count}/{limit} ttl={ttl}s",
    )
    if not allowed:
        record_step(
            "rate_limit.exceeded",
            statement=f"scope={scope} count={count}/{limit} retry_after={ttl}s",
        )
    return allowed, count, remaining, ttl


async def enforce_rate_limit(
    request: Request,
    response: Response,
    scope: str,
    identifier: str,
    limit: int,
    window_seconds: int,
) -> None:
    """Enforce Redis rate limit, setting standard X-RateLimit headers or raising 429."""
    allowed, _count, remaining, retry_after = await check_rate_limit(
        scope=scope,
        identifier=identifier,
        limit=limit,
        window_seconds=window_seconds,
    )
    headers = {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(retry_after),
    }
    request.state.rate_limit_headers = headers
    if not allowed:
        headers["Retry-After"] = str(retry_after)
        raise HTTPException(
            status_code=429,
            detail="请求过于频繁，请稍后再试。",
            headers=headers,
        )
    for header_name, header_value in headers.items():
        response.headers[header_name] = header_value


def extract_client_ip(request: Request) -> str:
    """Resolve the client IP address from X-Forwarded-For or connection metadata."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first_hop = forwarded.split(",")[0].strip()
        if first_hop:
            return first_hop
    return request.client.host if request.client else "unknown"


def make_ip_rate_limit(
    scope: str,
    limit_getter: Callable[[], int],
    window_getter: Callable[[], int],
) -> Callable[[Request, Response], Awaitable[None]]:
    """Create a reusable FastAPI dependency enforcing an IP-based rate limit."""

    async def _dependency(request: Request, response: Response) -> None:
        identifier = extract_client_ip(request)
        await enforce_rate_limit(
            request=request,
            response=response,
            scope=scope,
            identifier=identifier,
            limit=limit_getter(),
            window_seconds=window_getter(),
        )

    return _dependency


def _seconds_until_utc_midnight(now: datetime | None = None) -> int:
    current = now or datetime.now(timezone.utc)
    next_day = (current + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60, int((next_day - current).total_seconds()))


async def enforce_llm_quota(request: Request, user_id: str) -> None:
    """Enforce per-user LLM rate limit plus per-user and global daily chat quotas."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    day_key = now.strftime("%Y-%m-%d")
    daily_ttl = _seconds_until_utc_midnight(now)

    if settings.rate_limit_llm_requests > 0:
        allowed, _count, remaining, retry_after = await check_rate_limit(
            scope="llm_chat",
            identifier=user_id,
            limit=settings.rate_limit_llm_requests,
            window_seconds=settings.rate_limit_llm_window_seconds,
        )
        headers = {
            "X-RateLimit-Limit": str(settings.rate_limit_llm_requests),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(retry_after),
        }
        request.state.rate_limit_headers = headers
        if not allowed:
            headers["Retry-After"] = str(retry_after)
            raise HTTPException(
                status_code=429,
                detail="提问过于频繁，请稍后再试。",
                headers=headers,
            )

    if settings.llm_daily_user_limit > 0:
        allowed, _count, _remaining, retry_after = await check_rate_limit(
            scope=f"llm_daily_user:{day_key}",
            identifier=user_id,
            limit=settings.llm_daily_user_limit,
            window_seconds=daily_ttl,
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"你今日的对话额度已用完（每日上限 {settings.llm_daily_user_limit} 次），请明天再试。",
                headers={"Retry-After": str(retry_after)},
            )

    if settings.llm_daily_global_limit > 0:
        allowed, _count, _remaining, retry_after = await check_rate_limit(
            scope=f"llm_daily_global:{day_key}",
            identifier="all",
            limit=settings.llm_daily_global_limit,
            window_seconds=daily_ttl,
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="今日演示站总对话额度已用完，请明天再试。",
                headers={"Retry-After": str(retry_after)},
            )
