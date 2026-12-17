"""
add chat rate limit tracking

Revision ID: e8c7b1d4a902
Revises: 2d4e2e276f75
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8c7b1d4a902"
down_revision: Union[str, Sequence[str], None] = "2d4e2e276f75"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_rate_limit_attempts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "attempted_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index(
        "ix_chat_rate_limit_user_attempted_at",
        "chat_rate_limit_attempts",
        ["user_id", "attempted_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_chat_rate_limit_user_attempted_at",
        table_name="chat_rate_limit_attempts",
    )

    op.drop_table("chat_rate_limit_attempts")