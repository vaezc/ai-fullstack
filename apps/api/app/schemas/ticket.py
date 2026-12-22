import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import TraceStep

TicketCategory = Literal["it_support", "hr_service", "admin_request"]
TicketPriority = Literal["low", "normal", "high", "urgent"]
TicketStatus = Literal[
    "pending_approval",
    "open",
    "in_progress",
    "resolved",
    "rejected",
    "cancelled",
]
TicketScope = Literal["mine", "pending_approval", "all"]
TicketReviewDecision = Literal["approved", "rejected"]


class TicketTimelineEvent(BaseModel):
    action: str
    actor_name: str
    actor_role: str = "employee"
    at: str
    note: str | None = None


class ServiceTicketCreate(BaseModel):
    category: TicketCategory = "it_support"
    priority: TicketPriority = "normal"
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)


class ServiceTicketReviewRequest(BaseModel):
    decision: TicketReviewDecision
    comment: str | None = Field(default=None, max_length=1000)


class ServiceTicketStatusUpdate(BaseModel):
    status: TicketStatus
    note: str | None = Field(default=None, max_length=1000)


class ServiceTicketRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_no: str
    category: str
    priority: str
    title: str
    description: str
    status: str
    requester_id: uuid.UUID
    requester_name: str
    requester_email: str | None = None
    approver_id: uuid.UUID | None = None
    approver_name: str | None = None
    assignee_id: uuid.UUID | None = None
    assignee_name: str | None = None
    approval_comment: str | None = None
    approved_at: datetime | None = None
    conversation_id: uuid.UUID | None = None
    agent_run_id: uuid.UUID | None = None
    timeline: list[TicketTimelineEvent] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ServiceTicketResponse(BaseModel):
    ticket: ServiceTicketRead
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class ServiceTicketListResponse(BaseModel):
    tickets: list[ServiceTicketRead]
    scope: TicketScope = "mine"
    page: int = 1
    page_size: int = 10
    total: int = 0
    total_pages: int = 1
    status_counts: dict[str, int] = Field(default_factory=dict)
    pending_approval_count: int = 0
    request_id: str | None = None
    trace: list[TraceStep] | None = None
