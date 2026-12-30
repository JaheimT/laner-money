"""Accounts, and an account on every transaction.

Every existing transaction is put in a new "Current account" (opening
balance £0 on the day of the earliest transaction), so nothing is lost and
the balance starts as the sum of what's been logged. Edit that account
afterwards to set its real opening balance and date.

Revision ID: 0004
"""
import datetime

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

DEFAULT_ACCOUNT = "Current account"


def upgrade() -> None:
    accounts = op.create_table(
        "accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(50), nullable=False, unique=True),
        sa.Column("type", sa.String(10), nullable=False),
        sa.Column("opening_balance_pence", sa.Integer, nullable=False),
        sa.Column("opening_date", sa.Date, nullable=False),
    )

    conn = op.get_bind()
    earliest = conn.execute(sa.text("SELECT MIN(date) FROM transactions")).scalar()
    opening_date = (datetime.date.fromisoformat(earliest) if earliest
                    else datetime.date.today())
    op.bulk_insert(accounts, [{
        "id": 1, "name": DEFAULT_ACCOUNT, "type": "cash",
        "opening_balance_pence": 0, "opening_date": opening_date,
    }])

    # Three steps, because a required column can't be added to rows that
    # already exist: add it empty, fill it in, then make it required.
    with op.batch_alter_table("transactions") as batch:
        batch.add_column(sa.Column("account_id", sa.Integer, nullable=True))
    conn.execute(sa.text("UPDATE transactions SET account_id = 1"))
    with op.batch_alter_table("transactions") as batch:
        batch.alter_column("account_id", existing_type=sa.Integer, nullable=False)
        batch.create_foreign_key("fk_transactions_account_id", "accounts",
                                 ["account_id"], ["id"])
        batch.create_index("ix_transactions_account_id", ["account_id"])


def downgrade() -> None:
    with op.batch_alter_table("transactions") as batch:
        batch.drop_index("ix_transactions_account_id")
        batch.drop_constraint("fk_transactions_account_id", type_="foreignkey")
        batch.drop_column("account_id")
    op.drop_table("accounts")
