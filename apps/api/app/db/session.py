from collections.abc import AsyncGenerator

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.observability import record_step

settings = get_settings()

engine = create_async_engine(
    settings.async_database_url,
    echo=settings.app_env == "development" and settings.db_echo,
    pool_pre_ping=True,
    hide_parameters=True,
)


@event.listens_for(engine.sync_engine, "before_cursor_execute")
def trace_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
    record_step("sql.execute", statement=statement)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session for request-scoped operations."""
    async with async_session_factory() as session:
        yield session


async def check_db_connection() -> tuple[bool, str]:
    """Verify PostgreSQL connectivity via a lightweight SELECT 1 query."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:
        return False, f"error: {exc.__class__.__name__}"


async def close_db() -> None:
    """Dispose the async SQLAlchemy engine."""
    await engine.dispose()
