import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.observability import record_step, trace_payload
from app.core.rate_limit import make_ip_rate_limit
from app.core.security import create_access_token, password_hash, set_auth_cookie
from app.db.session import get_db
from app.models import User
from app.schemas.auth import UserCreate, UserCreated, UserRead

router = APIRouter(tags=["users"])

register_rate_limit = make_ip_rate_limit(
    "auth_register",
    lambda: get_settings().rate_limit_auth_requests,
    lambda: get_settings().rate_limit_auth_window_seconds,
)


@router.post(
    "/users",
    status_code=201,
    response_model=UserCreated,
    response_model_exclude_none=True,
    dependencies=[Depends(register_rate_limit)],
)
async def create_user(
    payload: UserCreate,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
):
    record_step("validation.passed")
    expected_invite_code = get_settings().register_invite_code.strip()
    if expected_invite_code:
        provided_code = (payload.invite_code or "").strip()
        if not provided_code or not hmac.compare_digest(provided_code, expected_invite_code):
            record_step("invite_code.invalid")
            raise HTTPException(status_code=403, detail="邀请码无效或未填写，请联系管理员获取。")
    try:
        existing = await session.scalar(select(User.id).where(User.email == str(payload.email)))
        if existing is not None:
            await session.rollback()
            record_step("email.conflict")
            raise HTTPException(status_code=409, detail="这个邮箱已经注册，请更换邮箱。")

        hashed = await run_in_threadpool(password_hash.hash, payload.password.get_secret_value())
        record_step("password.hashed")
        user = User(
            email=str(payload.email),
            display_name=payload.display_name,
            role=payload.role,
            hashed_password=hashed,
        )
        session.add(user)
        record_step("session.added")
        await session.flush()
        record_step("session.flushed")
        await session.commit()
        record_step("transaction.committed")
    except (SQLAlchemyError, OSError) as exc:
        try:
            await session.rollback()
            record_step("transaction.rolled_back")
        except (SQLAlchemyError, OSError):
            record_step("transaction.rollback_failed")
        if isinstance(exc, IntegrityError) and getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(status_code=409, detail="这个邮箱已经注册，请更换邮箱。") from None
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    token, expires_in = create_access_token(user.id)
    set_auth_cookie(response, token, expires_in)
    record_step("response.ready")
    return {"user": UserRead.model_validate(user), **trace_payload()}
