import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.db.session import get_db
from app.models import User
from app.observability import record_step, trace_payload

router = APIRouter(tags=["users"])
password_hash = PasswordHash.recommended()


class UserCreate(BaseModel):
    email: EmailStr = Field(max_length=255)
    display_name: str = Field(min_length=1, max_length=100)
    password: SecretStr = Field(min_length=8, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str | None
    is_active: bool
    created_at: datetime


class TraceStep(BaseModel):
    event: str
    elapsed_ms: float
    statement: str | None = None


class UserCreated(BaseModel):
    user: UserRead
    request_id: str
    trace: list[TraceStep] | None = None


@router.post("/users", status_code=201, response_model=UserCreated, response_model_exclude_none=True)
async def create_user(payload: UserCreate, session: Annotated[AsyncSession, Depends(get_db)]):
    record_step("validation.passed")
    try:
        existing = await session.scalar(select(User.id).where(User.email == str(payload.email)))
        if existing is not None:
            await session.rollback()
            record_step("email.conflict")
            raise HTTPException(status_code=409, detail="这个邮箱已经注册，请更换邮箱。")

        hashed = await run_in_threadpool(password_hash.hash, payload.password.get_secret_value())
        record_step("password.hashed")
        user = User(email=str(payload.email), display_name=payload.display_name, hashed_password=hashed)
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

    record_step("response.ready")
    return {"user": UserRead.model_validate(user), **trace_payload()}
