from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.deps import get_current_user, require_authenticated_user
from app.core.observability import record_step, trace_payload
from app.core.rate_limit import make_ip_rate_limit
from app.core.security import clear_auth_cookie, create_access_token, set_auth_cookie, verify_password
from app.db.session import get_db
from app.models import User
from app.schemas.auth import (
    AuthConfigResponse,
    CurrentUserResponse,
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    UserRead,
    UserProfileUpdate,
)

router = APIRouter(prefix="/auth", tags=["auth"])

login_rate_limit = make_ip_rate_limit(
    "auth_login",
    lambda: get_settings().rate_limit_auth_requests,
    lambda: get_settings().rate_limit_auth_window_seconds,
)


@router.get("/config", response_model=AuthConfigResponse)
async def read_auth_config():
    """Return public auth and capability configuration flags for the frontend."""
    settings = get_settings()
    return {
        "invite_code_required": bool(settings.register_invite_code.strip()),
        "document_async_upload_enabled": settings.is_document_async_upload_available,
    }


@router.post(
    "/login",
    response_model=LoginResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(login_rate_limit)],
)
async def login(
    payload: LoginRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Authenticate a user by email and password, issuing an HttpOnly JWT cookie and token."""
    user = await session.scalar(select(User).where(User.email == str(payload.email)))
    if user is None or not user.is_active:
        record_step("auth.login_failed")
        raise HTTPException(status_code=401, detail="邮箱或密码错误。")

    password_ok = await run_in_threadpool(
        verify_password,
        payload.password.get_secret_value(),
        user.hashed_password,
    )
    if not password_ok:
        record_step("auth.login_failed")
        raise HTTPException(status_code=401, detail="邮箱或密码错误。")

    token, expires_in = create_access_token(user.id)
    set_auth_cookie(response, token, expires_in)
    record_step("auth.login_succeeded")
    return {
        "user": UserRead.model_validate(user),
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        **trace_payload(),
    }


@router.get("/me", response_model=CurrentUserResponse, response_model_exclude_none=True)
async def read_current_user(
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Return the currently authenticated user's public profile."""
    return {
        "user": UserRead.model_validate(current_user),
        **trace_payload(),
    }


@router.patch("/me", response_model=CurrentUserResponse, response_model_exclude_none=True)
async def update_current_user(
    payload: UserProfileUpdate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    current_user.display_name = payload.display_name
    await session.commit()
    record_step("auth.update_succeeded")
    return {
        "user": UserRead.model_validate(current_user),
        **trace_payload(),
    }


@router.post("/logout", response_model=LogoutResponse, response_model_exclude_none=True)
async def logout(response: Response):
    """Clear the authentication cookie."""
    clear_auth_cookie(response)
    record_step("auth.logged_out")
    return {"ok": True, **trace_payload()}
