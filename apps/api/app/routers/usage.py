from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_authenticated_user
from app.core.observability import record_step, trace_payload
from app.db.session import get_db
from app.models import TokenUsageLog, User
from app.schemas.usage import (
    UsageByModel,
    UsageRecordCreate,
    UsageRecordRead,
    UsageRecordResponse,
    UsageSummary,
    UsageSummaryResponse,
)

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get("/summary", response_model=UsageSummaryResponse, response_model_exclude_none=True)
async def read_usage_summary(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Aggregate token usage statistics for the authenticated user."""
    stmt = (
        select(
            TokenUsageLog.model,
            func.count(TokenUsageLog.id).label("request_count"),
            func.coalesce(func.sum(TokenUsageLog.prompt_tokens), 0).label("prompt_tokens"),
            func.coalesce(func.sum(TokenUsageLog.completion_tokens), 0).label("completion_tokens"),
            func.coalesce(func.sum(TokenUsageLog.total_tokens), 0).label("total_tokens"),
        )
        .where(TokenUsageLog.user_id == current_user.id)
        .group_by(TokenUsageLog.model)
        .order_by(func.coalesce(func.sum(TokenUsageLog.total_tokens), 0).desc(), TokenUsageLog.model.asc())
    )
    rows = (await session.execute(stmt)).all()
    by_model = [
        UsageByModel(
            model=row.model,
            request_count=int(row.request_count),
            prompt_tokens=int(row.prompt_tokens),
            completion_tokens=int(row.completion_tokens),
            total_tokens=int(row.total_tokens),
        )
        for row in rows
    ]
    summary = UsageSummary(
        request_count=sum(item.request_count for item in by_model),
        prompt_tokens=sum(item.prompt_tokens for item in by_model),
        completion_tokens=sum(item.completion_tokens for item in by_model),
        total_tokens=sum(item.total_tokens for item in by_model),
        by_model=by_model,
    )
    record_step("usage.summarized")
    return {"summary": summary, **trace_payload()}


@router.post(
    "/records",
    status_code=201,
    response_model=UsageRecordResponse,
    response_model_exclude_none=True,
)
async def create_usage_record(
    payload: UsageRecordCreate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Persist a token usage log entry for the authenticated user."""
    record = TokenUsageLog(
        user_id=current_user.id,
        model=payload.model,
        prompt_tokens=payload.prompt_tokens,
        completion_tokens=payload.completion_tokens,
        total_tokens=payload.prompt_tokens + payload.completion_tokens,
    )
    try:
        session.add(record)
        await session.flush()
        await session.commit()
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("usage.recorded")
    return {"record": UsageRecordRead.model_validate(record), **trace_payload()}
