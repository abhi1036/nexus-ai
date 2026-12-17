
"""make conversation user required

Revision ID: 1c1af83428a7
Revises: bbbdf83f306b
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '1c1af83428a7'
down_revision: Union[str, Sequence[str], None] = 'bbbdf83f306b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        'conversations',
        'user_id',
        existing_type=sa.UUID(),
        nullable=False
    )


def downgrade() -> None:
    op.alter_column(
        'conversations',
        'user_id',
        existing_type=sa.UUID(),
        nullable=True
    )
