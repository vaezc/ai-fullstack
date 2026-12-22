import math
import secrets
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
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
    ServiceTicketReviewRequest,
    ServiceTicketStatusUpdate,
    TicketCategory,
    TicketScope,
    TicketStatus,
    TicketTimelineEvent,
)

router = APIRouter(prefix="/tickets", tags=["tickets"])

APPROVER_ROLES = {"approver", "admin"}


def is_approver_user(user: User) -> bool:
    return getattr(user, "role", "employee") in APPROVER_ROLES


def format_actor_name(user: User | None) -> str:
    if user is None:
        return "未知用户"
    return (user.display_name or "").strip() or user.email


def generate_ticket_no(now: datetime | None = None) -> str:
    """Generate a human-readable enterprise ticket number such as TK-20261218-A3F9."""
    current = now or datetime.now(timezone.utc)
    suffix = secrets.token_hex(2).upper()
    return f"TK-{current.strftime('%Y%m%d')}-{suffix}"


def build_timeline_event(
    action: str,
    actor: User,
    *,
    note: str | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "action": action,
        "actor_name": format_actor_name(actor),
        "actor_role": getattr(actor, "role", "employee"),
        "at": (at or datetime.now(timezone.utc)).isoformat(),
    }
    if note and note.strip():
        event["note"] = note.strip()
    return event


def append_ticket_timeline(
    ticket: ServiceTicket,
    action: str,
    actor: User,
    *,
    note: str | None = None,
    at: datetime | None = None,
) -> None:
    meta = dict(ticket.metadata_json or {})
    timeline = list(meta.get("timeline") or [])
    timeline.append(build_timeline_event(action, actor, note=note, at=at))
    meta["timeline"] = timeline
    ticket.metadata_json = meta


def _parse_timeline(ticket: ServiceTicket) -> list[TicketTimelineEvent]:
    raw = (ticket.metadata_json or {}).get("timeline")
    if not isinstance(raw, list):
        return []
    events: list[TicketTimelineEvent] = []
    for item in raw:
        if isinstance(item, dict) and item.get("action") and item.get("actor_name") and item.get("at"):
            events.append(
                TicketTimelineEvent(
                    action=str(item["action"]),
                    actor_name=str(item["actor_name"]),
                    actor_role=str(item.get("actor_role") or "employee"),
                    at=str(item["at"]),
                    note=str(item["note"]) if item.get("note") else None,
                )
            )
    return events


async def serialize_tickets(
    session: AsyncSession,
    tickets: list[ServiceTicket],
    known_users: dict[uuid.UUID, User] | None = None,
) -> list[ServiceTicketRead]:
    user_map: dict[uuid.UUID, User] = dict(known_users or {})
    missing_ids: set[uuid.UUID] = set()
    for ticket in tickets:
        for uid in (ticket.user_id, ticket.approver_id, ticket.assignee_id):
            if uid is not None and uid not in user_map:
                missing_ids.add(uid)

    if missing_ids:
        rows = (await session.execute(select(User).where(User.id.in_(missing_ids)))).scalars().all()
        for row in rows:
            user_map[row.id] = row

    result: list[ServiceTicketRead] = []
    for ticket in tickets:
        requester = user_map.get(ticket.user_id)
        approver = user_map.get(ticket.approver_id) if ticket.approver_id else None
        assignee = user_map.get(ticket.assignee_id) if ticket.assignee_id else None
        result.append(
            ServiceTicketRead(
                id=ticket.id,
                ticket_no=ticket.ticket_no,
                category=ticket.category,
                priority=ticket.priority,
                title=ticket.title,
                description=ticket.description,
                status=ticket.status,
                requester_id=ticket.user_id,
                requester_name=format_actor_name(requester),
                requester_email=requester.email if requester else None,
                approver_id=ticket.approver_id,
                approver_name=format_actor_name(approver) if approver else None,
                assignee_id=ticket.assignee_id,
                assignee_name=format_actor_name(assignee) if assignee else None,
                approval_comment=ticket.approval_comment,
                approved_at=ticket.approved_at,
                conversation_id=ticket.conversation_id,
                agent_run_id=ticket.agent_run_id,
                timeline=_parse_timeline(ticket),
                created_at=ticket.created_at,
                updated_at=ticket.updated_at,
            )
        )
    return result


@router.get("", response_model=ServiceTicketListResponse, response_model_exclude_none=True)
async def list_tickets(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    scope: TicketScope = Query(default="mine"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    status: TicketStatus | None = Query(default=None),
    category: TicketCategory | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
):
    """List service tickets with server-side pagination, filtering, and role scoping."""
    approver = is_approver_user(current_user)
    effective_scope: TicketScope = scope
    if not approver and scope != "mine":
        raise HTTPException(status_code=403, detail="仅审批人或管理员可查看审批队列与全局工单。")

    base_conditions = []
    if effective_scope == "mine":
        base_conditions.append(ServiceTicket.user_id == current_user.id)
    elif effective_scope == "pending_approval":
        base_conditions.append(ServiceTicket.status == "pending_approval")
        base_conditions.append(ServiceTicket.user_id != current_user.id)

    # Aggregate status counts across the entire current scope (independent of page/status filter)
    status_counts: dict[str, int] = {
        "all": 0,
        "pending_approval": 0,
        "open": 0,
        "in_progress": 0,
        "resolved": 0,
        "rejected": 0,
        "cancelled": 0,
    }
    group_stmt = select(ServiceTicket.status, func.count(ServiceTicket.id)).group_by(
        ServiceTicket.status
    )
    if base_conditions:
        group_stmt = group_stmt.where(*base_conditions)
    for row_status, row_count in (await session.execute(group_stmt)).all():
        cnt = int(row_count or 0)
        if row_status in status_counts:
            status_counts[row_status] = cnt
        status_counts["all"] += cnt

    filter_conditions = list(base_conditions)
    if status is not None:
        filter_conditions.append(ServiceTicket.status == status)
    if category is not None:
        filter_conditions.append(ServiceTicket.category == category)

    search_term = (q or "").strip()
    search_join_needed = bool(search_term)
    if search_term:
        pattern = f"%{search_term}%"
        filter_conditions.append(
            or_(
                ServiceTicket.ticket_no.ilike(pattern),
                ServiceTicket.title.ilike(pattern),
                ServiceTicket.description.ilike(pattern),
                User.display_name.ilike(pattern),
                User.email.ilike(pattern),
            )
        )

    count_stmt = select(func.count(ServiceTicket.id)).select_from(ServiceTicket)
    data_stmt = select(ServiceTicket)
    if search_join_needed:
        count_stmt = count_stmt.outerjoin(User, ServiceTicket.user_id == User.id)
        data_stmt = data_stmt.outerjoin(User, ServiceTicket.user_id == User.id)
    if filter_conditions:
        count_stmt = count_stmt.where(*filter_conditions)
        data_stmt = data_stmt.where(*filter_conditions)

    total = int((await session.execute(count_stmt)).scalar() or 0)
    total_pages = max(1, math.ceil(total / page_size))
    safe_page = min(page, total_pages)
    offset = (safe_page - 1) * page_size

    data_stmt = (
        data_stmt.order_by(ServiceTicket.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    items = list((await session.execute(data_stmt)).scalars().all())

    pending_approval_count = 0
    if approver:
        pending_stmt = select(func.count(ServiceTicket.id)).where(
            ServiceTicket.status == "pending_approval",
            ServiceTicket.user_id != current_user.id,
        )
        pending_approval_count = int((await session.execute(pending_stmt)).scalar() or 0)

    serialized = await serialize_tickets(session, items, {current_user.id: current_user})
    record_step(
        "ticket.listed",
        statement=f"scope={effective_scope} page={safe_page}/{total_pages} total={total}",
    )
    return {
        "tickets": serialized,
        "scope": effective_scope,
        "page": safe_page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
        "status_counts": status_counts,
        "pending_approval_count": pending_approval_count,
        **trace_payload(),
    }


@router.post("", status_code=201, response_model=ServiceTicketResponse, response_model_exclude_none=True)
async def create_ticket(
    payload: ServiceTicketCreate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a service ticket directly from the service desk tab (enters pending_approval)."""
    title = payload.title.strip()
    description = payload.description.strip()
    if not title or not description:
        raise HTTPException(status_code=422, detail="工单标题和详细说明不能为空。")

    now = datetime.now(timezone.utc)
    ticket = ServiceTicket(
        ticket_no=generate_ticket_no(now),
        user_id=current_user.id,
        category=payload.category,
        priority=payload.priority,
        title=title[:200],
        description=description[:4000],
        status="pending_approval",
        metadata_json={
            "source": "manual",
            "timeline": [build_timeline_event("submitted", current_user, note="手动提交工单，等待审批", at=now)],
        },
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

    serialized = (await serialize_tickets(session, [ticket], {current_user.id: current_user}))[0]
    record_step("ticket.created", statement=f"ticket_no={ticket.ticket_no} category={ticket.category}")
    return {
        "ticket": serialized,
        **trace_payload(),
    }


@router.post("/{ticket_id}/review", response_model=ServiceTicketResponse, response_model_exclude_none=True)
async def review_ticket(
    ticket_id: uuid.UUID,
    payload: ServiceTicketReviewRequest,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Approve or reject a pending service ticket with strict Separation of Duties (SoD)."""
    if not is_approver_user(current_user):
        raise HTTPException(status_code=403, detail="仅审批人或管理员账号可执行工单审批。")

    ticket = (
        await session.execute(select(ServiceTicket).where(ServiceTicket.id == ticket_id))
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="工单不存在。")

    if ticket.user_id == current_user.id:
        raise HTTPException(
            status_code=403,
            detail="职责分离限制：发起人不能审批自己提交的工单，请由其他审批人账号处理。",
        )

    if ticket.status != "pending_approval":
        raise HTTPException(
            status_code=409,
            detail=f"该工单当前状态为 {ticket.status}，无法重复审批。",
        )

    now = datetime.now(timezone.utc)
    comment = (payload.comment or "").strip() or None
    ticket.approver_id = current_user.id
    ticket.approval_comment = comment
    ticket.approved_at = now
    ticket.updated_at = now

    if payload.decision == "approved":
        ticket.status = "open"
        append_ticket_timeline(
            ticket,
            "approved",
            current_user,
            note=comment or "审批通过，已进入待受理队列",
            at=now,
        )
    else:
        ticket.status = "rejected"
        append_ticket_timeline(
            ticket,
            "rejected",
            current_user,
            note=comment or "审批未通过，已驳回",
            at=now,
        )

    try:
        await session.commit()
        await session.refresh(ticket)
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    serialized = (await serialize_tickets(session, [ticket], {current_user.id: current_user}))[0]
    record_step("ticket.reviewed", statement=f"ticket_no={ticket.ticket_no} decision={payload.decision}")
    return {
        "ticket": serialized,
        **trace_payload(),
    }


@router.patch("/{ticket_id}", response_model=ServiceTicketResponse, response_model_exclude_none=True)
async def update_ticket_status(
    ticket_id: uuid.UUID,
    payload: ServiceTicketStatusUpdate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Update ticket lifecycle status with role-based permissions and SoD checks."""
    ticket = (
        await session.execute(select(ServiceTicket).where(ServiceTicket.id == ticket_id))
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="工单不存在或无权访问。")

    is_owner = ticket.user_id == current_user.id
    approver = is_approver_user(current_user)
    if not is_owner and not approver:
        raise HTTPException(status_code=404, detail="工单不存在或无权访问。")

    now = datetime.now(timezone.utc)
    note = (payload.note or "").strip() or None

    if payload.status == "cancelled":
        if not is_owner:
            raise HTTPException(status_code=403, detail="仅工单发起人可撤回或取消自己的工单。")
        if ticket.status not in {"pending_approval", "open"}:
            raise HTTPException(status_code=409, detail="当前状态的工单已无法取消。")
        ticket.status = "cancelled"
        append_ticket_timeline(ticket, "cancelled", current_user, note=note or "发起人已撤回工单", at=now)
    elif payload.status in {"in_progress", "resolved"}:
        if not approver:
            raise HTTPException(status_code=403, detail="仅审批人或服务台受理人可流转处理状态。")
        if is_owner:
            raise HTTPException(
                status_code=403,
                detail="职责分离限制：发起人不能受理或完结自己提交的工单，请由其他审批人/服务台处理。",
            )
        if ticket.status == "pending_approval":
            raise HTTPException(status_code=409, detail="该工单尚未通过审批，请先完成审批。")
        if payload.status == "in_progress" and ticket.status != "open":
            raise HTTPException(status_code=409, detail="仅待受理工单可标记为处理中。")
        if payload.status == "resolved" and ticket.status not in {"open", "in_progress"}:
            raise HTTPException(status_code=409, detail="仅待受理或处理中的工单可标记为已解决。")

        ticket.status = payload.status
        ticket.assignee_id = current_user.id
        append_ticket_timeline(
            ticket,
            "in_progress" if payload.status == "in_progress" else "resolved",
            current_user,
            note=note or ("已接单开始处理" if payload.status == "in_progress" else "问题已处理完成并结单"),
            at=now,
        )
    else:
        raise HTTPException(
            status_code=422,
            detail="请使用审批接口执行通过/驳回，或选择有效的工单流转状态。",
        )

    ticket.updated_at = now
    try:
        await session.commit()
        await session.refresh(ticket)
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    serialized = (await serialize_tickets(session, [ticket], {current_user.id: current_user}))[0]
    record_step("ticket.updated", statement=f"ticket_no={ticket.ticket_no} status={ticket.status}")
    return {
        "ticket": serialized,
        **trace_payload(),
    }
