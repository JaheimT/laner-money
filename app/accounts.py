"""Accounts and their balances.

An account's balance = its opening balance + every transaction in it dated
from the opening date up to today. Debts hold negative balances (money
owed), so net worth is simply the sum of every balance.
"""

import datetime
from dataclasses import dataclass, field

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models import Account, Transaction
from app.validation import CleanAccount

TYPE_LABELS = {
    "cash": "Cash: current, savings",
    "investment": "Investments",
    "pension": "Pension",
    "property": "Property",
    "debt": "Debt: credit card, loan, overdraft",
}


@dataclass
class AccountBalance:
    account: Account
    balance_pence: int

    @property
    def owed_pence(self) -> int:
        """For debts: how much is owed, as a positive number."""
        return -self.balance_pence


@dataclass
class Overview:
    assets: list[AccountBalance] = field(default_factory=list)
    debts: list[AccountBalance] = field(default_factory=list)

    @property
    def total_assets_pence(self) -> int:
        return sum(a.balance_pence for a in self.assets)

    @property
    def total_owed_pence(self) -> int:
        return sum(d.owed_pence for d in self.debts)

    @property
    def net_worth_pence(self) -> int:
        return self.total_assets_pence - self.total_owed_pence

    @property
    def cash_pence(self) -> int:
        return sum(a.balance_pence for a in self.assets if a.account.type == "cash")

    @property
    def is_empty(self) -> bool:
        return not self.assets and not self.debts


def overview(session: Session, today: datetime.date | None = None) -> Overview:
    today = today or datetime.date.today()
    # One query: each account's transaction total, counting only those from
    # its opening date up to today (future-dated ones haven't happened yet).
    totals = dict(session.execute(
        select(Transaction.account_id, func.sum(Transaction.amount_pence))
        .join(Account, and_(Account.id == Transaction.account_id,
                            Transaction.date >= Account.opening_date))
        .where(Transaction.date <= today)
        .group_by(Transaction.account_id)
    ).all())

    result = Overview()
    for account in session.scalars(select(Account).order_by(func.lower(Account.name))):
        row = AccountBalance(account, account.opening_balance_pence + totals.get(account.id, 0))
        (result.debts if account.is_debt else result.assets).append(row)
    return result


def get(session: Session, account_id: int) -> Account | None:
    return session.get(Account, account_id) if 0 < account_id < 2**63 else None


def name_taken(session: Session, name: str, except_id: int | None = None) -> bool:
    """Names are unique ignoring case, so "ISA" and "isa" can't both exist."""
    query = select(Account.id).where(func.lower(Account.name) == name.lower())
    if except_id is not None:
        query = query.where(Account.id != except_id)
    return session.scalar(query) is not None


def create(session: Session, clean: CleanAccount) -> Account:
    account = Account(**vars(clean))
    session.add(account)
    session.commit()
    return account


def update(session: Session, account: Account, clean: CleanAccount) -> None:
    for key, value in vars(clean).items():
        setattr(account, key, value)
    session.commit()


def default_account_id(session: Session) -> int | None:
    """The account of the last transaction entered; else the first account made."""
    return (session.scalar(select(Transaction.account_id)
                           .order_by(Transaction.id.desc()).limit(1))
            or session.scalar(select(Account.id).order_by(Account.id).limit(1)))
