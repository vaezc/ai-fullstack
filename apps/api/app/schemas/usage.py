import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import TraceStep


class UsageByModel(BaseModel):
    model: str
    request_count: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class UsageSummary(BaseModel):
    request_count: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    by_model: list[UsageByModel]


class UsageSummaryResponse(BaseModel):
    summary: UsageSummary
    request_id: str
    trace: list[TraceStep] | None = None


class UsageRecordCreate(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    prompt_tokens: int = Field(ge=0, le=1_000_000)
    completion_tokens: int = Field(ge=0, le=1_000_000)

    @field_validator("model", mode="before")
    @classmethod
    def strip_model(cls, value):
        return value.strip() if isinstance(value, str) else value


class UsageRecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    created_at: datetime


class UsageRecordResponse(BaseModel):
    record: UsageRecordRead
    request_id: str
    trace: list[TraceStep] | None = None
