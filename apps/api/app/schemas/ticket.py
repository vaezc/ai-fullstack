import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import TraceStep

TicketCategory = Literal["it_support", "hr_service", "admin_request"]
TicketPriority = Literal["low", "normal", "high", "urgent"]
TicketStatus = Literal["open", "in_progress", "resolved", "cancelled"]


class ServiceTicketCreate(BaseModel):
    category: TicketCategory = "it_support"
    priority: TicketPriority = "normal"
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)


class ServiceTicketStatusUpdate(BaseModel):
    status: TicketStatus


class ServiceTicketRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_no: str
    category: str
    priority: str
    title: str
    description: str
    status: str
    conversation_id: uuid.UUID | None = None
    agent_run_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class ServiceTicketResponse(BaseModel):
    ticket: ServiceTicketRead
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class ServiceTicketListResponse(BaseModel):
    tickets: list[ServiceTicketRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None
