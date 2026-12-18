import secrets
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_authenticated_user
from app.core.observability import record_step, trace_payload
from app.db.session import get_db
from app.models import ServiceTicket, User
from app.schemas.ticket import (
    ServiceTicketCreate,
    ServiceTicketListResponse,
    ServiceTicketRead,
    ServiceTicketResponse,
    ServiceTicketStatusUpdate,
)

router = APIRouter(prefix="/tickets", tags=["tickets"])


def generate_ticket_no(now: datetime | None = None) -> str:
    """Generate a human-readable enterprise ticket number such as TK-20261218-A3F9."""
    current = now or datetime.now(timezone.utc)
    suffix = secrets.token_hex(2).upper()
    return f"TK-{current.strftime('%Y%m%d')}-{suffix}"


@router.get("", response_model=ServiceTicketListResponse, response_model_exclude_none=True)
async def list_tickets(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """List IT/HR/Admin service tickets submitted by the authenticated user."""
    stmt = (
        select(ServiceTicket)
        .where(ServiceTicket.user_id == current_user.id)
        .order_by(ServiceTicket.created_at.desc())
        .limit(50)
    )
    items = (await session.execute(stmt)).scalars().all()
    record_step("ticket.listed")
    return {
        "tickets": [ServiceTicketRead.model_validate(item) for item in items],
        **trace_payload(),
    }


@router.post("", status_code=201, response_model=ServiceTicketResponse, response_model_exclude_none=True)
async def create_ticket(
    payload: ServiceTicketCreate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a service ticket directly from the service desk tab."""
    title = payload.title.strip()
    description = payload.description.strip()
    if not title or not description:
        raise HTTPException(status_code=422, detail="工单标题和详细说明不能为空。")

    ticket = ServiceTicket(
        ticket_no=generate_ticket_no(),
        user_id=current_user.id,
        category=payload.category,
        priority=payload.priority,
        title=title[:200],
        description=description[:4000],
        status="open",
        metadata_json={"source": "manual"},
    )
    try:
        session.add(ticket)
        await session.flush()
        await session.commit()
        await session.refresh(ticket)
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("ticket.created", statement=f"ticket_no={ticket.ticket_no} category={ticket.category}")
    return {
        "ticket": ServiceTicketRead.model_validate(ticket),
        **trace_payload(),
    }


@router.patch("/{ticket_id}", response_model=ServiceTicketResponse, response_model_exclude_none=True)
async def update_ticket_status(
    ticket_id: uuid.UUID,
    payload: ServiceTicketStatusUpdate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Update the status of a service ticket owned by the authenticated user."""
    stmt = select(ServiceTicket).where(
        ServiceTicket.id == ticket_id,
        ServiceTicket.user_id == current_user.id,
    )
    ticket = (await session.execute(stmt)).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="工单不存在或无权访问。")

    ticket.status = payload.status
    ticket.updated_at = datetime.now(timezone.utc)
    try:
        await session.commit()
        await session.refresh(ticket)
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("ticket.updated", statement=f"ticket_no={ticket.ticket_no} status={ticket.status}")
    return {
        "ticket": ServiceTicketRead.model_validate(ticket),
        **trace_payload(),
    }
