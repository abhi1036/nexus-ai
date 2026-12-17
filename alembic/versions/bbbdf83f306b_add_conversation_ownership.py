
"""add conversation ownership

Revision ID: bbbdf83f306b
Revises: 277d5550a8a0
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'bbbdf83f306b'
down_revision: Union[str, Sequence[str], None] = '277d5550a8a0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'conversations',
        sa.Column('user_id', sa.UUID(), nullable=True)
    )

    op.create_index(
        'ix_conversations_user_id',
        'conversations',
        ['user_id'],
        unique=False
    )

    op.create_foreign_key(
        'fk_conversations_user_id_users',
        'conversations',
        'users',
        ['user_id'],
        ['id'],
        ondelete='RESTRICT'
    )


def downgrade() -> None:
    op.drop_constraint(
        'fk_conversations_user_id_users',
        'conversations',
        type_='foreignkey'
    )

    op.drop_index(
        'ix_conversations_user_id',
        table_name='conversations'
    )

    op.drop_column('conversations', 'user_id')
