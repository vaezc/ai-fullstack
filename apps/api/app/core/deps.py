from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.observability import record_step
from app.core.rate_limit import enforce_rate_limit
from app.core.security import InvalidTokenError, decode_access_token
from app.db.session import get_db
from app.models import User


def extract_access_token(request: Request) -> tuple[str | None, str | None]:
    """Extract access token from explicit Bearer header first, falling back to HttpOnly cookie."""
    auth_header = request.headers.get("authorization")
    if auth_header:
        scheme, _, credentials = auth_header.partition(" ")
        if scheme.lower() == "bearer" and credentials.strip():
            return credentials.strip(), "bearer"

    settings = get_settings()
    cookie_token = request.cookies.get(settings.auth_cookie_name)
    if cookie_token:
        return cookie_token, "cookie"

    return None, None


async def get_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Resolve and validate the authenticated active User from Bearer header or HttpOnly cookie."""
    token, source = extract_access_token(request)
    if not token or not source:
        record_step("auth.rejected", statement="reason=missing_token")
        raise HTTPException(
            status_code=401,
            detail="未登录或登录已过期，请先登录。",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = decode_access_token(token)
    except InvalidTokenError:
        record_step("auth.rejected", statement=f"source={source} reason=invalid_token")
        raise HTTPException(
            status_code=401,
            detail="登录凭证无效或已过期，请重新登录。",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        record_step("auth.rejected", statement=f"source={source} reason=user_unavailable")
        raise HTTPException(
            status_code=401,
            detail="账号不存在或已停用。",
            headers={"WWW-Authenticate": "Bearer"},
        )

    record_step("auth.verified", statement=f"source={source}")
    return user


async def require_authenticated_user(
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Enforce per-user Redis rate limiting after verifying authentication."""
    settings = get_settings()
    await enforce_rate_limit(
        request=request,
        response=response,
        scope="api_usage",
        identifier=str(current_user.id),
        limit=settings.rate_limit_api_requests,
        window_seconds=settings.rate_limit_api_window_seconds,
    )
    return current_user
