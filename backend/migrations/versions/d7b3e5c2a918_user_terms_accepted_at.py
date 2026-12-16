"""record when a user accepted the terms and confirmed their age

Revision ID: d7b3e5c2a918
Revises: c4e9a1f7d203
Create Date: 2026-12-16

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd7b3e5c2a918'
down_revision: Union[str, Sequence[str], None] = 'c4e9a1f7d203'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing accounts stay null: they never ticked the box
    op.add_column('users', sa.Column('terms_accepted_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'terms_accepted_at')
