import dataclasses
import datetime as dt
import json
from decimal import Decimal

import pytest

from simplefin.models import (
    Account,
    AccountSet,
    Holding,
    Organization,
    ServerInfo,
    Transaction,
)


def load_fixture(name: str) -> dict:
    with open(f"tests/fixtures/{name}.json") as f:
        return json.load(f)


def test_account_from_fixture():
    data = load_fixture("transactions")["accounts"][0]

    account = Account.from_dict(data)

    assert account.id == "Demo Savings"
    assert account.name == "SimpleFIN Savings"
    assert account.currency == "USD"
    assert account.balance == Decimal("114125.50")
    assert account.available_balance == Decimal("114125.50")
    assert account.balance_date == dt.datetime(2025, 1, 11, tzinfo=dt.UTC)
    assert account.org == Organization(
        sfin_url="https://beta-bridge.simplefin.org/simplefin",
        id="simplefin.demoorg",
        name="SimpleFIN Demo",
        domain="beta-bridge.simplefin.org",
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
    assert account.raw is response["accounts"][0]
    assert account.org.raw is response["accounts"][0]["org"]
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


def test_account_set_errors():
    account_set = AccountSet.from_dict({"errors": ["Bank down"], "accounts": []})

    assert account_set.errors == ("Bank down",)
    assert AccountSet.from_dict({"accounts": []}).errors == ()


def test_server_info():
    response = load_fixture("info")

    info = ServerInfo.from_dict(response)

    assert info.versions == ("1.0",)
    assert info.raw is response


def test_server_info_missing_versions_are_empty():
    assert ServerInfo.from_dict({}) == ServerInfo()
    assert ServerInfo.from_dict({"versions": None}).versions == ()
