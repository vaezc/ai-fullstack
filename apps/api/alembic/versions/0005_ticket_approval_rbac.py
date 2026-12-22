"""add user role and ticket approval workflow fields

Revision ID: 0005_ticket_approval_rbac
Revises: 0004_service_tickets
Create Date: 2026-12-22 09:05:00+08:00

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0005_ticket_approval_rbac"
down_revision: str | Sequence[str] | None = "0004_service_tickets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "role",
            sa.String(length=32),
            server_default=sa.text("'employee'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_users_users_role"),
        "users",
        "role IN ('employee', 'approver', 'admin')",
    )

    op.add_column(
        "service_tickets",
        sa.Column("approver_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "service_tickets",
        sa.Column("assignee_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "service_tickets",
        sa.Column("approval_comment", sa.Text(), nullable=True),
    )
    op.add_column(
        "service_tickets",
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_service_tickets_approver_id_users"),
        "service_tickets",
        "users",
        ["approver_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_service_tickets_assignee_id_users"),
        "service_tickets",
        "users",
        ["assignee_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_service_tickets_approver_id"),
        "service_tickets",
        ["approver_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_service_tickets_assignee_id"),
        "service_tickets",
        ["assignee_id"],
        unique=False,
    )

    op.drop_constraint(
        op.f("ck_service_tickets_service_tickets_status"),
        "service_tickets",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_service_tickets_service_tickets_status"),
        "service_tickets",
        "status IN ('pending_approval', 'open', 'in_progress', 'resolved', 'rejected', 'cancelled')",
    )
    op.alter_column(
        "service_tickets",
        "status",
        server_default=sa.text("'pending_approval'"),
    )


def downgrade() -> None:
    op.alter_column(
        "service_tickets",
        "status",
        server_default=sa.text("'open'"),
    )
    op.execute(
        "UPDATE service_tickets SET status = 'open' WHERE status IN ('pending_approval', 'rejected')"
    )
    op.drop_constraint(
        op.f("ck_service_tickets_service_tickets_status"),
        "service_tickets",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_service_tickets_service_tickets_status"),
        "service_tickets",
        "status IN ('open', 'in_progress', 'resolved', 'cancelled')",
    )
    op.drop_index(op.f("ix_service_tickets_assignee_id"), table_name="service_tickets")
    op.drop_index(op.f("ix_service_tickets_approver_id"), table_name="service_tickets")
    op.drop_constraint(
        op.f("fk_service_tickets_assignee_id_users"),
        "service_tickets",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_service_tickets_approver_id_users"),
        "service_tickets",
        type_="foreignkey",
    )
    op.drop_column("service_tickets", "approved_at")
    op.drop_column("service_tickets", "approval_comment")
    op.drop_column("service_tickets", "assignee_id")
    op.drop_column("service_tickets", "approver_id")

    op.drop_constraint(op.f("ck_users_users_role"), "users", type_="check")
    op.drop_column("users", "role")
