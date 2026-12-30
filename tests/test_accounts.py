import datetime

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app import accounts
from app.db import MIGRATIONS_DIR, SessionLocal
from app.models import Account, Transaction
from app.validation import validate_account
from tests.conftest import csrf_from

d = datetime.date
TODAY = d(2040, 1, 20)   # far from other tests' data


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def test_debt_balance_is_stored_negative_and_zero_is_allowed():
    clean, errors = validate_account("Credit card", "debt", "840.00", "2026-12-01", TODAY)
    assert not errors and clean.opening_balance_pence == -84000
    clean, errors = validate_account("  New   ISA ", "investment", "0", "2026-12-01", TODAY)
    assert not errors and clean.opening_balance_pence == 0 and clean.name == "New ISA"


def test_bad_account_input():
    _, errors = validate_account("", "crypto", "-5", "2040-01-21", TODAY)
    assert set(errors) == {"name", "type", "balance", "date"}
    assert "future" in errors["date"]
    _, errors = validate_account("<script>", "cash", "1", "2040-01-01", TODAY)
    assert "name" in errors
    _, errors = validate_account("x" * 51, "cash", "1", "2040-01-01", TODAY)
    assert "50 characters" in errors["name"]


# ---------------------------------------------------------------------------
# Balances
# ---------------------------------------------------------------------------
def test_balance_counts_transactions_from_opening_date_to_today():
    with SessionLocal() as s:
        acct = Account(name="Balance test", type="cash", opening_balance_pence=10000,
                       opening_date=d(2040, 1, 10))
        card = Account(name="Balance test card", type="debt", opening_balance_pence=-5000,
                       opening_date=d(2040, 1, 10))
        s.add_all([acct, card])
        s.flush()
        s.add_all([
            Transaction(account_id=acct.id, amount_pence=-999, category="X", date=d(2040, 1, 9)),   # before
            Transaction(account_id=acct.id, amount_pence=-1500, category="X", date=d(2040, 1, 10)),
            Transaction(account_id=acct.id, amount_pence=3000, category="X", date=d(2040, 1, 20)),
            Transaction(account_id=acct.id, amount_pence=-777, category="X", date=d(2040, 2, 1)),   # future
            Transaction(account_id=card.id, amount_pence=-2500, category="X", date=d(2040, 1, 15)),
        ])
        s.commit()
        o = accounts.overview(s, TODAY)

    by_name = {r.account.name: r for r in o.assets + o.debts}
    assert by_name["Balance test"].balance_pence == 10000 - 1500 + 3000
    card_row = by_name["Balance test card"]
    assert card_row in o.debts and card_row.owed_pence == 7500     # owed more after spending


def test_overview_totals():
    def row(type_, pence):
        return accounts.AccountBalance(
            Account(name=type_, type=type_, opening_balance_pence=0, opening_date=TODAY), pence)
    o = accounts.Overview(assets=[row("cash", 30000), row("pension", 100000)],
                          debts=[row("debt", -8400)])
    assert o.total_assets_pence == 130000 and o.total_owed_pence == 8400
    assert o.net_worth_pence == 121600 and o.cash_pence == 30000


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def post_account(client, url="/accounts", **fields):
    data = {"name": "Savings", "type": "cash", "balance": "100.00", "date": "2026-12-01",
            "csrf_token": csrf_from(client.get("/accounts/new").text)}
    data.update(fields)
    return client.post(url, data=data, follow_redirects=False)


def account_id(name: str) -> int:
    with SessionLocal() as s:
        return s.query(Account).filter_by(name=name).one().id


def test_add_edit_and_list_accounts(client):
    assert "Accounts" in client.get("/").text            # in the sidebar
    r = post_account(client, name="Page test card", type="debt", balance="250")
    assert r.status_code == 303 and r.headers["location"] == "/accounts"
    page = client.get("/accounts").text
    assert "Page test card" in page and "What I owe" in page

    acct = account_id("Page test card")
    form = client.get(f"/accounts/{acct}/edit").text
    assert 'value="250.00"' in form                       # owed shown as typed, not negative
    r = post_account(client, url=f"/accounts/{acct}", name="Page test loan", type="debt",
                     balance="200")
    assert r.status_code == 303
    with SessionLocal() as s:
        a = s.get(Account, acct)
        assert a.name == "Page test loan" and a.opening_balance_pence == -20000


def test_duplicate_name_rejected_ignoring_case(client):
    post_account(client, name="Dup test")
    r = post_account(client, name="DUP TEST")
    assert r.status_code == 400 and "already have an account" in r.text
    # Saving an account under its own name is fine.
    acct = account_id("Dup test")
    assert post_account(client, url=f"/accounts/{acct}", name="dup test").status_code == 303


def test_account_errors_csrf_and_404(client):
    r = post_account(client, name="", balance="abc")
    assert r.status_code == 400 and "Please fix" in r.text
    assert post_account(client, name="Csrf test", csrf_token="nope").status_code == 403
    assert client.get("/accounts/999999/edit").status_code == 404
    assert post_account(client, url="/accounts/999999", name="Ghost").status_code == 404


def test_new_transactions_go_in_last_used_account(client):
    post_account(client, name="Last used test")
    acct = account_id("Last used test")
    with SessionLocal() as s:
        s.add(Transaction(account_id=acct, amount_pence=-1, category="X", date=TODAY))
        s.commit()
        assert accounts.default_account_id(s) == acct


# ---------------------------------------------------------------------------
# Migration 0004 on a database that already has real transactions
# ---------------------------------------------------------------------------
def test_migration_puts_existing_transactions_in_current_account(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0003")
        conn.execute(text("INSERT INTO transactions (amount_pence, category, date) VALUES "
                          "(-500, 'Food', '2026-11-26'), (-300, 'Bus', '2026-11-25')"))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
        assert conn.execute(text("SELECT id, name, type, opening_balance_pence, opening_date "
                                 "FROM accounts")).all() == [
            (1, "Current account", "cash", 0, "2026-11-25")]
        assert conn.execute(text("SELECT DISTINCT account_id FROM transactions")).all() == [(1,)]
