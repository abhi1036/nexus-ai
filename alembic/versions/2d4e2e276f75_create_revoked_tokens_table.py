
"""create revoked tokens table

Revision ID: 2d4e2e276f75
Revises: 15aadc5922ab
Create Date: 2026-12-16 17:48:37.841465
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "2d4e2e276f75"
down_revision: Union[str, Sequence[str], None] = "15aadc5922ab"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "revoked_tokens",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("jti", sa.String(length=36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("jti"),
    )

    op.create_index(
        "ix_revoked_tokens_jti",
        "revoked_tokens",
        ["jti"],
        unique=True,
    )

    op.create_index(
        "ix_revoked_tokens_expires_at",
        "revoked_tokens",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_revoked_tokens_expires_at",
        table_name="revoked_tokens",
    )

    op.drop_index(
        "ix_revoked_tokens_jti",
        table_name="revoked_tokens",
    )

    op.drop_table("revoked_tokens")
