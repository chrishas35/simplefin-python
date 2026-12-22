import dataclasses
import datetime as dt
import json
from decimal import Decimal

import pytest

from simplefin.models import (
    Account,
    AccountSet,
    Connection,
    Holding,
    Organization,
    ResponseError,
    Transaction,
)

DEMO_CONNECTION = Connection(
    id="CON-SIMPLEFIN-DEMO",
    name="SimpleFIN Demo",
    org_id="simplefin.demoorg",
    org_name="SimpleFIN Bridge",
    org_url="https://beta-bridge.simplefin.org",
    sfin_url="https://beta-bridge.simplefin.org/simplefin",
)


def load_fixture(name: str) -> dict:
    with open(f"tests/fixtures/{name}.json") as f:
        return json.load(f)


def test_account_from_fixture():
    account = AccountSet.from_dict(load_fixture("transactions")).accounts[0]

    assert account.id == "Demo Savings"
    assert account.name == "SimpleFIN Savings"
    assert account.conn_id == "CON-SIMPLEFIN-DEMO"
    assert account.connection == DEMO_CONNECTION
    assert account.currency == "USD"
    assert account.balance == Decimal("114125.50")
    assert account.available_balance == Decimal("114125.50")
    assert account.balance_date == dt.datetime(2025, 1, 11, tzinfo=dt.UTC)
    # Version 2 has no organization, so it's built from the connection
    assert account.org == Organization(
        sfin_url="https://beta-bridge.simplefin.org/simplefin",
        id="simplefin.demoorg",
        name="SimpleFIN Bridge",
        url="https://beta-bridge.simplefin.org",
    )
    assert account.transactions[0] == Transaction(
        id="1736496000",
        posted=dt.datetime(2025, 1, 10, 8, tzinfo=dt.UTC),
        amount=Decimal("-50.00"),
        description="Fishing bait",
        transacted_at=dt.datetime(2025, 1, 10, 8, tzinfo=dt.UTC),
        payee="John's Fishin Shack",
        memo="JOHNS FISHIN SHACK BAIT",
    )
    assert account.holdings == (
        Holding(
            id="25bc4910-4cb4-437b-9924-ee98003651c5",
            symbol="AAPL",
            description="Shares of Apple",
            shares=Decimal("550.0"),
            currency="USD",
            market_value=Decimal("105884.8"),
            cost_basis=Decimal("55.00"),
            purchase_price=Decimal("0.10"),
            created=dt.datetime(1980, 12, 12, tzinfo=dt.UTC),
        ),
    )


def test_models_keep_the_original_objects():
    response = load_fixture("transactions")

    account_set = AccountSet.from_dict(response)
    account = account_set.accounts[0]

    assert account_set.raw is response
    assert account_set.connections[0].raw is response["connections"][0]
    assert account.raw is response["accounts"][0]
    assert account.connection.raw is response["connections"][0]
    assert account.org.raw is response["connections"][0]
    assert account.transactions[0].raw is response["accounts"][0]["transactions"][0]
    assert account.holdings[0].raw is response["accounts"][0]["holdings"][0]


def test_raw_is_left_out_of_equality_and_repr():
    data = {"sfin-url": "https://example.com/simplefin"}

    org = Organization.from_dict(data)

    assert org == Organization(sfin_url="https://example.com/simplefin")
    assert "raw" not in repr(org)


def test_models_are_frozen():
    org = Organization(sfin_url="https://example.com/simplefin")

    with pytest.raises(dataclasses.FrozenInstanceError):
        org.name = "Example Bank"  # ty: ignore[invalid-assignment]


@pytest.mark.parametrize(
    "data",
    [
        {"id": "ACT-1"},
        {
            "id": "ACT-1",
            "org": None,
            "name": None,
            "currency": None,
            "balance": None,
            "balance-date": None,
            "available-balance": None,
            "transactions": None,
            "holdings": None,
            "extra": None,
        },
    ],
    ids=["omitted", "null"],
)
def test_account_missing_fields_are_empty(data: dict):
    assert Account.from_dict(data) == Account(id="ACT-1")


def test_organization_missing_fields_are_none():
    assert Organization.from_dict({}) == Organization()


def test_account_extra():
    data = load_fixture("account")["accounts"][0]
    data["extra"] = {"account-open-date": 978360153}

    assert Account.from_dict(data).extra == {"account-open-date": 978360153}


@pytest.mark.parametrize(
    "fields, posted, pending",
    [
        ({"posted": 1736496000}, dt.datetime(2025, 1, 10, 8, tzinfo=dt.UTC), False),
        # The protocol sets posted to 0 for pending transactions
        ({"posted": 0}, None, True),
        (
            {"posted": 1736496000, "pending": True},
            dt.datetime(2025, 1, 10, 8, tzinfo=dt.UTC),
            True,
        ),
        (
            {"posted": 1736496000, "pending": False},
            dt.datetime(2025, 1, 10, 8, tzinfo=dt.UTC),
            False,
        ),
        # Only a posted of 0 means pending, not a missing one
        ({}, None, False),
    ],
    ids=["posted", "posted-zero", "marked-pending", "marked-not-pending", "no-posted"],
)
def test_transaction_pending(fields: dict, posted: dt.datetime | None, pending: bool):
    txn = Transaction.from_dict(
        {"id": "TRN-1", "amount": "-5.00", "description": "Coffee", **fields}
    )

    assert txn.posted == posted
    assert txn.pending is pending


def test_transaction_missing_fields_are_empty():
    assert Transaction.from_dict({}) == Transaction()


@pytest.mark.parametrize(
    "amount, expected",
    [("-5.10", Decimal("-5.10")), (-5.1, Decimal("-5.1")), (12, Decimal(12))],
    ids=["string", "float", "int"],
)
def test_amounts_are_decimals(amount: str | float, expected: Decimal):
    txn = Transaction.from_dict(
        {"id": "TRN-1", "posted": 0, "amount": amount, "description": "Coffee"}
    )

    assert txn.amount == expected
    assert type(txn.amount) is Decimal


def test_holding_missing_and_empty_fields_are_none():
    holding = Holding.from_dict(
        {"id": "HOL-1", "currency": "", "shares": "", "market_value": None}
    )

    assert holding == Holding(id="HOL-1")


def test_account_set_connections():
    account_set = AccountSet.from_dict(load_fixture("accounts"))

    assert account_set.connections == (DEMO_CONNECTION,)
    assert {a.connection for a in account_set.accounts} == {DEMO_CONNECTION}


def test_accounts_find_their_own_connection():
    response = {
        "connections": [
            {"conn_id": "CON-1", "name": "My Bank - Jill", "org_name": "My Bank"},
            {"conn_id": "CON-2", "name": "My Bank - Jeff", "org_name": "My Bank"},
        ],
        "accounts": [
            {"id": "ACT-1", "conn_id": "CON-2"},
            {"id": "ACT-2", "conn_id": "CON-1"},
        ],
    }

    jeff, jill = AccountSet.from_dict(response).accounts

    assert jeff.connection.name == "My Bank - Jeff"
    assert jill.connection.name == "My Bank - Jill"
    assert jeff.org.name == jill.org.name == "My Bank"


def test_organization_name_falls_back_to_the_connection_name():
    connection = Connection.from_dict({"conn_id": "CON-1", "name": "My Bank"})

    assert Organization.from_connection(connection).name == "My Bank"


@pytest.mark.parametrize(
    "response",
    [
        # Not in the response's connections
        {"connections": [], "accounts": [{"id": "ACT-1", "conn_id": "CON-1"}]},
        # No connection at all
        {"accounts": [{"id": "ACT-1"}]},
    ],
    ids=["unknown", "missing"],
)
def test_account_without_its_connection(response: dict):
    account = AccountSet.from_dict(response).accounts[0]

    assert account.connection == Connection()
    assert account.org == Organization()


def test_connection_missing_fields_are_none():
    assert Connection.from_dict({}) == Connection()


def test_version_1_account():
    data = {
        "id": "Demo Savings",
        "org": {
            "domain": "beta-bridge.simplefin.org",
            "sfin-url": "https://beta-bridge.simplefin.org/simplefin",
            "name": "SimpleFIN Demo",
            "url": "https://beta-bridge.simplefin.org",
            "id": "simplefin.demoorg",
        },
    }

    account = AccountSet.from_dict({"errors": [], "accounts": [data]}).accounts[0]

    assert account.conn_id is None
    assert account.connection == Connection()
    assert account.org == Organization(
        sfin_url="https://beta-bridge.simplefin.org/simplefin",
        id="simplefin.demoorg",
        name="SimpleFIN Demo",
        domain="beta-bridge.simplefin.org",
        url="https://beta-bridge.simplefin.org",
    )
    assert account.org.raw is data["org"]


def test_account_set_errors():
    error = {
        "code": "act.failed",
        "msg": "Failed to get all transactions. Try again later.",
        "account_id": "ACT-1",
    }

    account_set = AccountSet.from_dict({"errlist": [error], "accounts": []})

    assert account_set.errors == (
        ResponseError(
            code="act.failed",
            message="Failed to get all transactions. Try again later.",
            account_id="ACT-1",
        ),
    )
    assert account_set.errors[0].raw is error


def test_account_set_version_1_errors():
    account_set = AccountSet.from_dict({"errors": ["Bank down"], "accounts": []})

    assert account_set.errors == (ResponseError(message="Bank down"),)
    assert account_set.errors[0].raw == "Bank down"
    assert AccountSet.from_dict({"accounts": []}).errors == ()


def test_account_set_prefers_errlist_to_deprecated_errors():
    response = {
        "errlist": [{"code": "gen.auth", "msg": "No credentials provided"}],
        "errors": ["No credentials provided"],
        "accounts": [],
    }

    errors = AccountSet.from_dict(response).errors

    assert errors == (
        ResponseError(code="gen.auth", message="No credentials provided"),
    )


@pytest.mark.parametrize(
    "code, category",
    [
        ("gen.api", "gen"),
        ("con.auth", "con"),
        ("act.missingdata", "act"),
        # Unknown subcodes are handled by their prefix
        ("con.locked", "con"),
        ("gen.", "gen"),
        (None, None),
    ],
)
def test_error_category(code: str | None, category: str | None):
    assert ResponseError(code=code).category == category


@pytest.mark.parametrize(
    "error, text",
    [
        (
            ResponseError(code="con.auth", message="Authentication required"),
            "Authentication required",
        ),
        (ResponseError(code="con.auth"), "con.auth"),
        (ResponseError(), ""),
    ],
    ids=["message", "code", "empty"],
)
def test_error_str(error: ResponseError, text: str):
    assert str(error) == text
