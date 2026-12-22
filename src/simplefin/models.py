"""Typed models for SimpleFIN responses.

Each model is built from one object in a response with `from_dict`, and keeps
that object, unchanged, in `raw`. Only an account's ID is required: any other
field the server leaves out, or sends as null, is None or empty.

The client asks for version 2 of the SimpleFIN protocol, but the models also
read version 1 responses, from servers that don't support version 2.
"""

import datetime as dt
from collections.abc import Mapping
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
class Connection:
    """A login to an institution, added in version 2 of the protocol.

    Someone with two logins at the same bank has two connections, with the
    same institution fields.
    """

    id: str | None = None
    """The connection's ID."""
    name: str | None = None
    """A name for the connection, such as `My Bank - Jill`. It includes the
    institution's name, and may be just that."""
    org_id: str | None = None
    """The institution's ID."""
    org_name: str | None = None
    """The institution's name, if the server reports it."""
    org_url: str | None = None
    """The institution's website."""
    sfin_url: str | None = None
    """The root URL of the institution's SimpleFIN server."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The connection object from the response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build a connection from its object in a SimpleFIN response."""
        return cls(
            id=data.get("conn_id"),
            name=data.get("name"),
            org_id=data.get("org_id"),
            org_name=data.get("org_name"),
            org_url=data.get("org_url"),
            sfin_url=data.get("sfin_url"),
            raw=data,
        )


@dataclass(frozen=True, kw_only=True)
class Organization:
    """The institution an account is held at.

    Version 1 of the protocol sends it with each account. Version 2 replaces it
    with the account's `Connection`, so it's built from that connection's
    institution fields instead.
    """

    sfin_url: str | None = None
    """The root URL of the institution's SimpleFIN server."""
    id: str | None = None
    """The institution's ID."""
    name: str | None = None
    """The institution's name."""
    domain: str | None = None
    """The institution's domain name. Version 2 doesn't report it."""
    url: str | None = None
    """The institution's website."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The organization object from the response, unchanged, or in version 2
    the connection object it was built from."""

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

    @classmethod
    def from_connection(cls, connection: Connection) -> Self:
        """Build an organization from a version 2 connection's institution."""
        return cls(
            sfin_url=connection.sfin_url,
            id=connection.org_id,
            # The connection's name includes the institution's name, and may
            # be just that, so use it when the institution's isn't given
            name=connection.org_name or connection.name,
            url=connection.org_url,
            raw=connection.raw,
        )


@dataclass(frozen=True, kw_only=True)
class ResponseError:
    """An error SimpleFIN reported in a response, such as a connection that
    needs re-authenticating.

    The request still succeeded, but the data it names may be missing or out
    of date. It's data in the response, not an exception. `str()` gives its
    message.
    """

    code: str | None = None
    """The error code, such as `con.auth`. Its prefix, before the dot, says
    what the error is about: `gen` for general errors, `con` for a connection
    and `act` for an account. None for version 1 errors, which are only a
    message."""
    message: str | None = None
    """A message for the user. Sanitize it before displaying it, for example
    in HTML."""
    conn_id: str | None = None
    """The ID of the connection the error is about, if it's about one."""
    account_id: str | None = None
    """The ID of the account the error is about, if it's about one."""
    raw: dict[str, Any] | str = field(default="", repr=False, compare=False)
    """The error object from the response, unchanged, or the message string
    from a version 1 response."""

    @property
    def category(self) -> str | None:
        """The prefix of the error code: `gen`, `con` or `act`, or None
        without a code.

        The protocol says to handle a code you don't know by its prefix, so
        an unknown `con.` code is still about a connection.
        """
        return self.code.partition(".")[0] if self.code else None

    def __str__(self) -> str:
        return self.message or self.code or ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build an error from its object in a version 2 SimpleFIN response."""
        return cls(
            code=data.get("code"),
            message=data.get("msg"),
            conn_id=data.get("conn_id"),
            account_id=data.get("account_id"),
            raw=data,
        )

    @classmethod
    def from_message(cls, message: str) -> Self:
        """Build an error from a message string in a version 1 response."""
        return cls(message=message, raw=message)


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

    Holdings aren't part of the SimpleFIN protocol, but SimpleFIN Bridge
    reports them for investment accounts.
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
    conn_id: str | None = None
    """The ID of the account's connection. Version 1 doesn't report it."""
    connection: Connection = field(default_factory=Connection)
    """The account's connection, the login it's reached through. Its fields
    are all None in version 1, or when the response doesn't include it."""
    org: Organization = field(default_factory=Organization)
    """The institution the account is held at, from the account's connection
    in version 2. Its fields are all None when the server leaves it out."""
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
    def from_dict(
        cls,
        data: dict[str, Any],
        connections: Mapping[str, Connection] | None = None,
    ) -> Self:
        """Build an account from its object in a SimpleFIN response.

        Args:
            data: The account object.
            connections: The response's connections, by ID, to find the
                account's connection in. Version 1 responses have none.
        """
        account_id = data["id"]
        # A None ID would make get_transactions(account.id) fetch every account
        if not isinstance(account_id, str):
            raise TypeError(f"Account ID must be a string, not {account_id!r}")
        conn_id = data.get("conn_id")
        connection = (connections or {}).get(conn_id) if conn_id else None
        if connection is not None:
            org = Organization.from_connection(connection)
        else:
            connection = Connection()
            org = Organization.from_dict(data.get("org") or {})
        return cls(
            id=account_id,
            name=data.get("name"),
            conn_id=conn_id,
            connection=connection,
            org=org,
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
    """The accounts in a response, with their connections and the errors
    SimpleFIN reported."""

    accounts: tuple[Account, ...] = ()
    """The accounts, each with its transactions."""
    connections: tuple[Connection, ...] = ()
    """The connections the accounts are reached through. Empty in version 1."""
    errors: tuple[ResponseError, ...] = ()
    """The errors SimpleFIN reported, such as a connection that needs
    re-authenticating, whose data may be missing or out of date."""
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The response, unchanged."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build an account set from a SimpleFIN accounts response."""
        connections = tuple(
            Connection.from_dict(c) for c in data.get("connections") or []
        )
        by_id = {c.id: c for c in connections if c.id is not None}
        # Version 2 sends errlist, and may also send the deprecated errors
        # with the same errors as strings, so only fall back to errors
        if data.get("errlist") is not None:
            errors = tuple(ResponseError.from_dict(e) for e in data["errlist"])
        else:
            errors = tuple(
                ResponseError.from_message(e) for e in data.get("errors") or []
            )
        return cls(
            accounts=tuple(
                Account.from_dict(a, by_id) for a in data.get("accounts") or []
            ),
            connections=connections,
            errors=errors,
            raw=data,
        )
