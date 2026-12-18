import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ServiceTicket(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Enterprise IT/HR/Admin service ticket created via HITL agent approval or desk."""

    __tablename__ = "service_tickets"
    __table_args__ = (
        CheckConstraint(
            "category IN ('it_support', 'hr_service', 'admin_request')",
            name="service_tickets_category",
        ),
        CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="service_tickets_priority",
        ),
        CheckConstraint(
            "status IN ('open', 'in_progress', 'resolved', 'cancelled')",
            name="service_tickets_status",
        ),
    )

    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    category: Mapped[str] = mapped_column(
        String(32),
        default="it_support",
        server_default=text("'it_support'"),
        nullable=False,
    )
    priority: Mapped[str] = mapped_column(
        String(16),
        default="normal",
        server_default=text("'normal'"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        default="open",
        server_default=text("'open'"),
        nullable=False,
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
