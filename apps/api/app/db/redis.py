from redis.asyncio import Redis

from app.core.config import get_settings

_redis_client: Redis | None = None


def get_redis() -> Redis:
    """Return a shared async Redis client instance."""
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    return _redis_client


async def check_redis_connection() -> tuple[bool, str]:
    """Verify Redis connectivity via PING."""
    try:
        client = get_redis()
        await client.ping()
        return True, "ok"
    except Exception as exc:
        return False, f"error: {exc.__class__.__name__}"


async def close_redis() -> None:
    """Close and reset the shared async Redis client."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
