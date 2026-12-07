from collections.abc import AsyncIterator

import pytest_asyncio

from app.db.redis import close_redis
from app.db.session import close_db


@pytest_asyncio.fixture(scope="session", autouse=True)
async def close_infra_clients() -> AsyncIterator[None]:
    """Dispose shared database and Redis clients after the test session."""
    yield
    await close_redis()
    await close_db()
