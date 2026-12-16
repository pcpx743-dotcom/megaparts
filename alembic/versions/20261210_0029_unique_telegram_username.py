"""One account per Telegram @username (app/accounts.py link_telegram).

The Telegram id was already unique. A username can be dropped and taken by someone else,
so an older account could still show it: when two accounts share one, the account that
signed in most recently keeps it. Usernames are compared without case.

Revision ID: 20261210_0029
Revises: 20261209_0028
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261210_0029"
down_revision: str | None = "20261209_0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        UPDATE customers SET telegram_username = NULL
        WHERE id IN (
            SELECT id FROM (
                SELECT id, row_number() OVER (
                    PARTITION BY lower(telegram_username)
                    ORDER BY last_login_at DESC NULLS LAST, id DESC) AS place
                FROM customers WHERE telegram_username IS NOT NULL
            ) ranked WHERE place > 1)
    """)
    op.create_index("uq_customers_telegram_username", "customers", [sa.text("lower(telegram_username)")],
                    unique=True, postgresql_where=sa.text("telegram_username IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_customers_telegram_username", table_name="customers")
