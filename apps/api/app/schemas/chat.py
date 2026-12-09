import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import TraceStep


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=100)


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    model: str | None
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


class ConversationResponse(BaseModel):
    conversation: ConversationRead
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class ConversationListResponse(BaseModel):
    conversations: list[ConversationRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class ConversationDeleteResponse(BaseModel):
    ok: bool
    conversation_id: uuid.UUID
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    metadata_json: dict[str, Any] | None = None
    created_at: datetime


class MessageListResponse(BaseModel):
    conversation: ConversationRead
    messages: list[MessageRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class ChatStreamRequest(BaseModel):
    content: str = Field(min_length=1, max_length=16000)
    rag_enabled: bool = False
    model: str | None = Field(default=None, max_length=100)
