import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator

from app.schemas.common import TraceStep


class UserCreate(BaseModel):
    email: EmailStr = Field(max_length=255)
    display_name: str = Field(min_length=1, max_length=100)
    password: SecretStr = Field(min_length=8, max_length=128)
    role: Literal["employee", "approver"] = "employee"
    invite_code: str | None = Field(default=None, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("invite_code", mode="before")
    @classmethod
    def strip_invite_code(cls, value):
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str | None
    role: str = "employee"
    is_active: bool
    created_at: datetime


class UserCreated(BaseModel):
    user: UserRead
    request_id: str
    trace: list[TraceStep] | None = None


class LoginRequest(BaseModel):
    email: EmailStr = Field(max_length=255)
    password: SecretStr = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

class UserProfileUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class LoginResponse(BaseModel):
    user: UserRead
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    request_id: str
    trace: list[TraceStep] | None = None


class CurrentUserResponse(BaseModel):
    user: UserRead
    request_id: str
    trace: list[TraceStep] | None = None


class LogoutResponse(BaseModel):
    ok: bool = True
    request_id: str
    trace: list[TraceStep] | None = None


class AuthConfigResponse(BaseModel):
    invite_code_required: bool
    document_async_upload_enabled: bool = True
