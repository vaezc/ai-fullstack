import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.chat import MessageRead
from app.schemas.common import TraceStep
from app.schemas.document import DocumentRead
from app.schemas.ticket import ServiceTicketRead

MemoryCategory = Literal["preference", "fact", "project", "instruction"]


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    category: MemoryCategory = "preference"


class MemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    category: str
    content: str
    source_conversation_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class MemoryResponse(BaseModel):
    memory: MemoryRead
    embedding_provider: str
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class MemoryListResponse(BaseModel):
    memories: list[MemoryRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class MemoryDeleteResponse(BaseModel):
    ok: bool
    memory_id: uuid.UUID
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class AgentRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    status: str
    pending_tool_name: str | None = None
    pending_tool_args: dict[str, Any] | None = None
    decision: str | None = None
    result_summary: str | None = None
    created_at: datetime
    updated_at: datetime


class AgentRunListResponse(BaseModel):
    runs: list[AgentRunRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class AgentResumeRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    edited_content: str | None = Field(default=None, max_length=4000)


class AgentResumeResponse(BaseModel):
    run: AgentRunRead
    message: MessageRead
    created_memory: MemoryRead | None = None
    created_document: DocumentRead | None = None
    created_ticket: ServiceTicketRead | None = None
    request_id: str | None = None
    trace: list[TraceStep] | None = None
