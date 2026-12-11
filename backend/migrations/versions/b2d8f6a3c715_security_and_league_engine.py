"""account hardening, withdrawal approval, league gameweeks and standings

- users: email_verified, token_version; an FPL team is only exclusive once verified
- transactions: destination; AWAITING_APPROVAL status
- leagues: start_event, end_event, settled_at; cancelled status
- league_standings table

Revision ID: b2d8f6a3c715
Revises: a1c7e52d9f04
Create Date: 2026-11-16

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b2d8f6a3c715'
down_revision: Union[str, Sequence[str], None] = 'a1c7e52d9f04'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # New enum values must be committed before anything can use them
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE txstatus ADD VALUE IF NOT EXISTS 'AWAITING_APPROVAL'")
        op.execute("ALTER TYPE leaguestatus ADD VALUE IF NOT EXISTS 'cancelled'")

    op.add_column('users', sa.Column('email_verified', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('users', sa.Column('token_version', sa.Integer(), server_default=sa.text('0'), nullable=False))
    # The old index made any link exclusive, verified or not
    op.drop_index(op.f('ix_users_fpl_manager_id'), table_name='users')
    op.create_index(op.f('ix_users_fpl_manager_id'), 'users', ['fpl_manager_id'], unique=False)
    op.create_index(
        'uq_users_fpl_manager_id_verified', 'users', ['fpl_manager_id'], unique=True,
        postgresql_where=sa.text('fpl_verified'), sqlite_where=sa.text('fpl_verified'),
    )

    op.add_column('transactions', sa.Column('destination', sa.String(length=20), nullable=True))

    op.add_column('leagues', sa.Column('start_event', sa.Integer(), nullable=True))
    op.add_column('leagues', sa.Column('end_event', sa.Integer(), nullable=True))
    op.add_column('leagues', sa.Column('settled_at', sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        'league_standings',
        sa.Column('league_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('points', sa.Integer(), nullable=False),
        sa.Column('rank', sa.Integer(), nullable=False),
        sa.Column('through_event', sa.Integer(), nullable=True),
        sa.Column('team_name', sa.String(length=120), nullable=True),
        sa.Column('manager_name', sa.String(length=120), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['league_id'], ['leagues.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('league_id', 'user_id'),
    )


def downgrade() -> None:
    op.drop_table('league_standings')
    op.drop_column('leagues', 'settled_at')
    op.drop_column('leagues', 'end_event')
    op.drop_column('leagues', 'start_event')
    op.drop_column('transactions', 'destination')
    op.drop_index('uq_users_fpl_manager_id_verified', table_name='users')
    op.drop_index(op.f('ix_users_fpl_manager_id'), table_name='users')
    # Fails if two accounts now share an FPL team - resolve that by hand first
    op.create_index(op.f('ix_users_fpl_manager_id'), 'users', ['fpl_manager_id'], unique=True)
    op.drop_column('users', 'token_version')
    op.drop_column('users', 'email_verified')
    # The added enum values (AWAITING_APPROVAL, cancelled) are left in place:
    # Postgres can't drop an enum value, and rows may be using them.
