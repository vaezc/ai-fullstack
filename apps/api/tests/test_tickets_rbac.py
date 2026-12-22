import types
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.models import ServiceTicket, User
from app.routers.tickets import (
    create_ticket,
    list_tickets,
    review_ticket,
    update_ticket_status,
)
from app.schemas.ticket import (
    ServiceTicketCreate,
    ServiceTicketReviewRequest,
    ServiceTicketStatusUpdate,
)


def _make_user(role: str = "employee", name: str = "测试用户") -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        display_name=name,
        role=role,
        hashed_password="hashed-password",
        is_active=True,
        created_at=now,
        updated_at=now,
    )


def _make_ticket(owner: User, status: str = "pending_approval") -> ServiceTicket:
    now = datetime.now(timezone.utc)
    return ServiceTicket(
        id=uuid.uuid4(),
        ticket_no="TK-20261222-ABCD",
        user_id=owner.id,
        category="it_support",
        priority="high",
        title="申请开通内网 VPN",
        description="远程办公需要访问研发内网",
        status=status,
        metadata_json={"source": "manual", "timeline": []},
        created_at=now,
        updated_at=now,
    )


class _ScalarResult:
    def __init__(self, items):
        self._items = items

    def scalars(self):
        return self

    def all(self):
        return list(self._items)

    def scalar_one_or_none(self):
        return self._items[0] if self._items else None

    def scalar(self):
        return self._items


@pytest.mark.asyncio
async def test_employee_cannot_view_approval_queue():
    employee = _make_user("employee", "张三")
    fake_session = AsyncMock()
    fake_session.add = MagicMock()
    with pytest.raises(HTTPException) as exc:
        await list_tickets(employee, fake_session, scope="pending_approval")
    assert exc.value.status_code == 403
    assert "仅审批人" in exc.value.detail


@pytest.mark.asyncio
async def test_create_ticket_starts_in_pending_approval_with_timeline():
    employee = _make_user("employee", "张三")
    fake_session = AsyncMock()
    fake_session.add = MagicMock()

    async def _refresh(obj):
        now = datetime.now(timezone.utc)
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if getattr(obj, "updated_at", None) is None:
            obj.updated_at = now

    fake_session.refresh.side_effect = _refresh

    resp = await create_ticket(
        ServiceTicketCreate(
            category="it_support",
            priority="high",
            title="申请开通 VPN",
            description="需要远程调试服务",
        ),
        employee,
        fake_session,
    )
    ticket = resp["ticket"]
    assert ticket.status == "pending_approval"
    assert ticket.requester_id == employee.id
    assert ticket.requester_name == "张三"
    assert ticket.approver_id is None
    assert len(ticket.timeline) == 1
    assert ticket.timeline[0].action == "submitted"


@pytest.mark.asyncio
async def test_sod_prevents_approver_from_reviewing_own_ticket():
    approver = _make_user("approver", "李主管")
    own_ticket = _make_ticket(approver, status="pending_approval")
    fake_session = AsyncMock()
    fake_session.execute.return_value = _ScalarResult([own_ticket])

    with pytest.raises(HTTPException) as exc:
        await review_ticket(
            own_ticket.id,
            ServiceTicketReviewRequest(decision="approved", comment="自己批准"),
            approver,
            fake_session,
        )
    assert exc.value.status_code == 403
    assert "职责分离" in exc.value.detail


@pytest.mark.asyncio
async def test_approver_reviews_and_processes_employee_ticket():
    employee = _make_user("employee", "张三")
    approver = _make_user("approver", "李主管")
    ticket = _make_ticket(employee, status="pending_approval")

    fake_session = AsyncMock()
    # First execute: select ticket; second execute: load missing requester user
    fake_session.execute.side_effect = [
        _ScalarResult([ticket]),
        _ScalarResult([employee]),
    ]

    reviewed = await review_ticket(
        ticket.id,
        ServiceTicketReviewRequest(decision="approved", comment="同意开通 VPN"),
        approver,
        fake_session,
    )
    assert reviewed["ticket"].status == "open"
    assert reviewed["ticket"].approver_id == approver.id
    assert reviewed["ticket"].approver_name == "李主管"
    assert reviewed["ticket"].approval_comment == "同意开通 VPN"
    assert reviewed["ticket"].timeline[-1].action == "approved"

    # Now approver starts processing and resolves it
    fake_session.execute.side_effect = [
        _ScalarResult([ticket]),
        _ScalarResult([employee]),
    ]
    in_prog = await update_ticket_status(
        ticket.id,
        ServiceTicketStatusUpdate(status="in_progress", note="正在配置证书"),
        approver,
        fake_session,
    )
    assert in_prog["ticket"].status == "in_progress"
    assert in_prog["ticket"].assignee_id == approver.id

    fake_session.execute.side_effect = [
        _ScalarResult([ticket]),
        _ScalarResult([employee]),
    ]
    resolved = await update_ticket_status(
        ticket.id,
        ServiceTicketStatusUpdate(status="resolved", note="VPN 已开通"),
        approver,
        fake_session,
    )
    assert resolved["ticket"].status == "resolved"
    assert resolved["ticket"].timeline[-1].action == "resolved"


@pytest.mark.asyncio
async def test_employee_cannot_self_process_but_can_cancel_own_ticket():
    employee = _make_user("employee", "张三")
    ticket = _make_ticket(employee, status="pending_approval")
    fake_session = AsyncMock()
    fake_session.execute.return_value = _ScalarResult([ticket])

    with pytest.raises(HTTPException) as exc:
        await update_ticket_status(
            ticket.id,
            ServiceTicketStatusUpdate(status="in_progress"),
            employee,
            fake_session,
        )
    assert exc.value.status_code == 403

    fake_session.execute.return_value = _ScalarResult([ticket])
    cancelled = await update_ticket_status(
        ticket.id,
        ServiceTicketStatusUpdate(status="cancelled"),
        employee,
        fake_session,
    )
    assert cancelled["ticket"].status == "cancelled"
    assert cancelled["ticket"].timeline[-1].action == "cancelled"


@pytest.mark.asyncio
async def test_list_tickets_returns_pagination_and_status_counts():
    employee = _make_user("employee", "张三")
    page_items = [_make_ticket(employee, status="pending_approval") for _ in range(10)]

    fake_session = AsyncMock()
    # 1. status_counts group query -> 2. filtered total count -> 3. paged rows
    fake_session.execute.side_effect = [
        _ScalarResult([("pending_approval", 12), ("resolved", 3)]),
        _ScalarResult(15),
        _ScalarResult(page_items),
    ]

    resp = await list_tickets(
        employee,
        fake_session,
        scope="mine",
        page=1,
        page_size=10,
        status=None,
        category=None,
        q=None,
    )
    assert resp["page"] == 1
    assert resp["page_size"] == 10
    assert resp["total"] == 15
    assert resp["total_pages"] == 2
    assert len(resp["tickets"]) == 10
    assert resp["status_counts"]["pending_approval"] == 12
    assert resp["status_counts"]["resolved"] == 3
    assert resp["status_counts"]["all"] == 15
