import uuid
from datetime import datetime
from typing import Literal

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
    mode: Literal["hybrid", "vector", "lexical"] | None = None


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
    vector_score: float | None = None
    lexical_score: float | None = None
    vector_rank: int | None = None
    lexical_rank: int | None = None
    retrieval_mode: str = "hybrid"


class DocumentSearchResponse(BaseModel):
    query: str
    embedding_provider: str
    retrieval_mode: str = "hybrid"
    results: list[RetrievedChunkRead]
    request_id: str | None = None
    trace: list[TraceStep] | None = None
