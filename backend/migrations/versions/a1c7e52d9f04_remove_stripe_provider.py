"""remove STRIPE from the provider enum

Stripe support was removed; M-Pesa is the only payment provider. Postgres
cannot drop a value from an enum type, so the type is rebuilt.

Refuses to run if any transaction still references STRIPE - decide what to do
with those rows by hand rather than have a migration rewrite money records.

Revision ID: a1c7e52d9f04
Revises: 34626e6c8489
Create Date: 2026-11-16

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1c7e52d9f04'
down_revision: Union[str, Sequence[str], None] = '34626e6c8489'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _rebuild_provider_enum(values: tuple[str, ...]) -> None:
    quoted = ", ".join(f"'{v}'" for v in values)
    op.execute("ALTER TYPE provider RENAME TO provider_old")
    op.execute(f"CREATE TYPE provider AS ENUM ({quoted})")
    op.execute(
        "ALTER TABLE transactions ALTER COLUMN provider TYPE provider "
        "USING provider::text::provider"
    )
    op.execute("DROP TYPE provider_old")


def upgrade() -> None:
    bind = op.get_bind()
    stripe_rows = bind.execute(
        sa.text("SELECT count(*) FROM transactions WHERE provider::text = 'STRIPE'")
    ).scalar()
    if stripe_rows:
        raise RuntimeError(
            f"{stripe_rows} transaction(s) still have provider = 'STRIPE'. "
            "Review them, then delete them or set their provider to NULL before re-running this migration."
        )
    _rebuild_provider_enum(("MPESA",))


def downgrade() -> None:
    _rebuild_provider_enum(("MPESA", "STRIPE"))
