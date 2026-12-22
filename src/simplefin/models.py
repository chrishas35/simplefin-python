"""Typed models for SimpleFIN responses.

Each model is built from one object in a response with `from_dict`, and keeps
that object, unchanged, in `raw`. Only an account's ID is required: any other
field the server leaves out, or sends as null, is None or empty.
"""

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Self


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    # str() first, so a number sent as JSON float keeps the digits it was sent with
    return Decimal(str(value))


def _datetime(epoch: int | None) -> dt.datetime | None:
    # Some timestamps are 0 when there's no date, such as `posted` while pending
    return dt.datetime.fromtimestamp(epoch, dt.UTC) if epoch else None


@dataclass(frozen=True, kw_only=True)
class Organization:
    """The institution an account is held at."""

    sfin_url: str | None = None
    """The root URL of the institution's SimpleFIN server."""
    id: str | None = None
    """The institution's ID."""
    name: str | None = None
    """The institution's name."""
    domain: str | None = None
    """The institution's domain name."""
    url: str | None = None
    """The institution's website."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The organization object from the response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build an organization from its object in a SimpleFIN response."""
        return cls(
            sfin_url=data.get("sfin-url"),
            id=data.get("id"),
            name=data.get("name"),
            domain=data.get("domain"),
            url=data.get("url"),
            raw=data,
        )


@dataclass(frozen=True, kw_only=True)
class Transaction:
    """A transaction in an account."""

    id: str | None = None
    """The transaction's ID, unique within its account."""
    posted: dt.datetime | None = None
    """When the transaction posted, or None while it's pending."""
    amount: Decimal | None = None
    """The amount, in the account's currency. Money leaving the account is
    negative."""
    description: str | None = None
    """The description of the transaction."""
    transacted_at: dt.datetime | None = None
    """When the transaction happened, if the institution reports it. SimpleFIN
    Bridge selects date ranges by this time."""
    pending: bool = False
    """Whether the transaction is pending: the server marked it pending, or
    sent a `posted` of 0."""
    payee: str | None = None
    """Who the transaction was with, if the server reports it."""
    memo: str | None = None
    """The institution's memo for the transaction, if the server reports it."""
    extra: dict[str, Any] = field(default_factory=dict)
    """Extra data from the institution that the protocol doesn't define."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The transaction object from the response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build a transaction from its object in a SimpleFIN response."""
        return cls(
            id=data.get("id"),
            posted=_datetime(data.get("posted")),
            amount=_decimal(data.get("amount")),
            description=data.get("description"),
            transacted_at=_datetime(data.get("transacted_at")),
            # The protocol sets posted to 0 for pending transactions
            pending=data.get("pending") is True or data.get("posted") == 0,
            payee=data.get("payee"),
            memo=data.get("memo"),
            extra=data.get("extra") or {},
            raw=data,
        )


@dataclass(frozen=True, kw_only=True)
class Holding:
    """An investment held in an account, such as shares of a stock.

    Holdings aren't part of version 1 of the SimpleFIN protocol, but SimpleFIN
    Bridge reports them for investment accounts.
    """

    id: str | None = None
    """The holding's ID."""
    symbol: str | None = None
    """The ticker symbol, such as `AAPL`."""
    description: str | None = None
    """The description of the holding."""
    shares: Decimal | None = None
    """How many shares or units are held."""
    currency: str | None = None
    """The currency of the amounts below, if it's reported."""
    market_value: Decimal | None = None
    """What the holding is worth."""
    cost_basis: Decimal | None = None
    """What the holding cost in total."""
    purchase_price: Decimal | None = None
    """What each share or unit cost."""
    created: dt.datetime | None = None
    """When the holding was created."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The holding object from the response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build a holding from its object in a SimpleFIN Bridge response."""
        return cls(
            id=data.get("id"),
            symbol=data.get("symbol"),
            description=data.get("description"),
            shares=_decimal(data.get("shares")),
            currency=data.get("currency") or None,
            market_value=_decimal(data.get("market_value")),
            cost_basis=_decimal(data.get("cost_basis")),
            purchase_price=_decimal(data.get("purchase_price")),
            created=_datetime(data.get("created")),
            raw=data,
        )


@dataclass(frozen=True, kw_only=True)
class Account:
    """An account at an institution, with its balance."""

    id: str
    """The account's ID."""
    name: str | None = None
    """The account's name."""
    org: Organization = field(default_factory=Organization)
    """The institution the account is held at. Its fields are all None when
    the server leaves it out."""
    currency: str | None = None
    """The account's currency: an ISO 4217 code such as `USD`, or a URL for a
    custom currency."""
    balance: Decimal | None = None
    """The account's balance."""
    balance_date: dt.datetime | None = None
    """When the balance was last updated."""
    available_balance: Decimal | None = None
    """The balance available to spend, if the institution reports it."""
    transactions: tuple[Transaction, ...] = ()
    """The account's transactions. Empty when the request didn't ask for
    them."""
    holdings: tuple[Holding, ...] = ()
    """The account's investment holdings, if the server reports them."""
    extra: dict[str, Any] = field(default_factory=dict)
    """Extra data from the institution that the protocol doesn't define."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The account object from the response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build an account from its object in a SimpleFIN response."""
        account_id = data["id"]
        # A None ID would make get_transactions(account.id) fetch every account
        if not isinstance(account_id, str):
            raise TypeError(f"Account ID must be a string, not {account_id!r}")
        return cls(
            id=account_id,
            name=data.get("name"),
            org=Organization.from_dict(data.get("org") or {}),
            currency=data.get("currency"),
            balance=_decimal(data.get("balance")),
            balance_date=_datetime(data.get("balance-date")),
            available_balance=_decimal(data.get("available-balance")),
            transactions=tuple(
                Transaction.from_dict(t) for t in data.get("transactions") or []
            ),
            holdings=tuple(Holding.from_dict(h) for h in data.get("holdings") or []),
            extra=data.get("extra") or {},
            raw=data,
        )


@dataclass(frozen=True, kw_only=True)
class AccountSet:
    """The accounts in a response, with the errors SimpleFIN reported."""

    accounts: tuple[Account, ...] = ()
    """The accounts, each with its transactions."""
    errors: tuple[str, ...] = ()
    """The errors SimpleFIN reported, such as a connection that needs
    re-authenticating, whose data may be missing or out of date."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build an account set from a SimpleFIN accounts response."""
        return cls(
            accounts=tuple(Account.from_dict(a) for a in data.get("accounts") or []),
            errors=tuple(data.get("errors") or []),
            raw=data,
        )


@dataclass(frozen=True, kw_only=True)
class ServerInfo:
    """What the server reports about itself, from its `/info` endpoint."""

    versions: tuple[str, ...] = ()
    """The protocol versions the server says it supports, such as `("1.0",)`.
    Don't rely on this to check for a feature: SimpleFIN Bridge's demo server
    answers version 2 requests while reporting only `1.0` here."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build the server's information from a SimpleFIN `/info` response."""
        return cls(versions=tuple(data.get("versions") or []), raw=data)
