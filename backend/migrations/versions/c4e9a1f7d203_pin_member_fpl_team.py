"""pin each league member's FPL team

A member was scored from users.fpl_manager_id, so re-linking another team
mid-league changed whose points counted. The team is now recorded on the
membership at join time.

Revision ID: c4e9a1f7d203
Revises: b2d8f6a3c715
Create Date: 2026-12-11

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c4e9a1f7d203'
down_revision: Union[str, Sequence[str], None] = 'b2d8f6a3c715'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('league_members', sa.Column('fpl_manager_id', sa.Integer(), nullable=True))
    # Existing memberships: the best record available is the team linked now
    op.execute(
        "UPDATE league_members SET fpl_manager_id = users.fpl_manager_id "
        "FROM users WHERE users.id = league_members.user_id"
    )


def downgrade() -> None:
    op.drop_column('league_members', 'fpl_manager_id')
