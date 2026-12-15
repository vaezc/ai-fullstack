import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import TraceStep


class DocumentCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)
    content_type: str = Field(default="text/markdown", max_length=100)


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    content_type: str
    file_size: int
    status: str
    error_message: str | None = None
    chunk_count: int = 0
    created_at: datetime
    updated_at: datetime


class DocumentResponse(BaseModel):
    document: DocumentRead
    embedding_provider: str
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class DocumentAcceptedResponse(BaseModel):
    document: DocumentRead
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class DocumentListResponse(BaseModel):
    documents: list[DocumentRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class DocumentDeleteResponse(BaseModel):
    ok: bool
    document_id: uuid.UUID
    request_id: str | None = None
    trace: list[TraceStep] | None = None


class DocumentSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=3, ge=1, le=10)


class RetrievedChunkRead(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    chunk_index: int
    content: str
    score: float
    page_number: int | None = None
    block_type: str | None = None
    bbox: list[float] | None = None


class DocumentSearchResponse(BaseModel):
    query: str
    embedding_provider: str
    results: list[RetrievedChunkRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None
