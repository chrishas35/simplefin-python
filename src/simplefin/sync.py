"""State and merge logic for incremental sync.

This module does no I/O, so a client of any kind can use it: fetch a window of
transactions, then pass the response to `merge` with the caller's `SyncState`.
`SimpleFINClient.sync` does both steps.

The state keeps, for each account, a cursor and the IDs of recent
transactions. The cursor is the posted time of the newest transaction seen in
that account, or the time of the last sync if SimpleFIN reported no errors.
The next sync fetches from a little before it (the overlap),
because institutions post late and backdate, then drops the IDs it has already
seen. When SimpleFIN reports errors, a cursor only moves when its account
returns new transactions, so a stale connection can't push its cursor past data
it never delivered.
"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Self

from simplefin.models import Account, AccountSet, Transaction

DEFAULT_OVERLAP = dt.timedelta(days=7)
"""How far before its cursor each sync starts fetching."""

MAX_RANGE_DAYS = 90
"""The longest date range SimpleFIN Bridge returns in one request."""

STATE_VERSION = 1


def _timestamp(value: dt.datetime) -> int:
    return int(value.timestamp())


def _from_timestamp(value: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(value, dt.UTC)


@dataclass(frozen=True, kw_only=True)
class AccountState:
    """What a sync remembers about one account."""

    cursor: dt.datetime
    """The posted time of the newest transaction seen, or the time of the last
    sync that SimpleFIN reported no errors for, if later."""
    seen: Mapping[str, dt.datetime] = field(default_factory=dict)
    """The transactions seen recently enough to be fetched again, by ID. Each
    value is the later of the transaction's `posted` and `transacted_at`, which
    decides when the ID can be forgotten. Don't change it."""


@dataclass(frozen=True, kw_only=True)
class SyncState:
    """Where a sync left off, for you to store between syncs.

    Start with `SyncState()`. Each sync returns a new state in its result: store
    it, for example with `json.dump(state.to_dict(), f)`, and pass it to the
    next sync. The state stays small: for each account it holds a cursor and
    the IDs of the transactions near it, not the account's history.
    """

    accounts: Mapping[str, AccountState] = field(default_factory=dict)
    """The state of each account, by account ID. Don't change it."""
    overlap: dt.timedelta = DEFAULT_OVERLAP
    """The overlap the IDs in `accounts` were forgotten with. A sync never
    reports a transaction older than this before an account's cursor, since it
    can't tell whether it has seen it."""

    def to_dict(self) -> dict[str, Any]:
        """Return the state as a dictionary that can be saved as JSON."""
        return {
            "version": STATE_VERSION,
            "overlap": int(self.overlap.total_seconds()),
            "accounts": {
                account_id: {
                    "cursor": _timestamp(state.cursor),
                    "seen": {id_: _timestamp(t) for id_, t in state.seen.items()},
                }
                for account_id, state in self.accounts.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build a state from a dictionary made by `to_dict`.

        Raises:
            ValueError: The dictionary isn't a state this version understands.
        """
        try:
            if data["version"] != STATE_VERSION:
                raise ValueError(f"Unsupported sync state version: {data['version']!r}")
            return cls(
                accounts={
                    account_id: AccountState(
                        cursor=_from_timestamp(state["cursor"]),
                        seen={
                            id_: _from_timestamp(t) for id_, t in state["seen"].items()
                        },
                    )
                    for account_id, state in data["accounts"].items()
                },
                # Not in a state saved before this field was added
                overlap=dt.timedelta(
                    seconds=data.get("overlap", DEFAULT_OVERLAP.total_seconds())
                ),
            )
        except (AttributeError, KeyError, TypeError) as e:
            raise ValueError(f"Invalid sync state: {e!r}") from e


@dataclass(frozen=True, kw_only=True)
class SyncResult:
    """What a sync found."""

    new: tuple[tuple[str, Transaction], ...] = ()
    """The posted transactions not seen in an earlier sync, as
    `(account_id, transaction)` pairs from oldest to newest."""
    pending: tuple[tuple[str, Transaction], ...] = ()
    """The pending transactions the server reported, if the sync asked for
    them, as `(account_id, transaction)` pairs. These are a snapshot, not
    deduplicated or remembered: replace the pending transactions you stored
    with them."""
    accounts: tuple[Account, ...] = ()
    """The accounts in the response, with their balances. Their `transactions`
    are everything the server returned for the window, including ones already
    seen: use `new` instead."""
    errors: tuple[str, ...] = ()
    """The errors SimpleFIN reported, such as a connection that needs
    re-authenticating. Data for the affected accounts may be missing or out of
    date, and the sync doesn't say which accounts."""
    truncated: bool = False
    """Whether an account's window was cut to SimpleFIN Bridge's limit. Some
    transactions between its cursor and the window may be missing."""
    state: SyncState
    """The state to store and pass to the next sync."""


def txn_time(txn: Transaction) -> dt.datetime:
    """Return the later of a posted transaction's `posted` and `transacted_at`.

    SimpleFIN Bridge may select a transaction by either, so a transaction can
    be fetched again until both are older than the window.
    """
    assert txn.posted is not None
    return max(txn.posted, txn.transacted_at or txn.posted)


def window_start(
    state: SyncState,
    now: dt.datetime,
    *,
    account_id: str | None = None,
    overlap: dt.timedelta = DEFAULT_OVERLAP,
) -> tuple[dt.date, bool]:
    """Choose the first day, in UTC, for the next sync to fetch.

    It's the earliest of the accounts' cursors, less the overlap, but never
    further back than SimpleFIN Bridge allows. The date is the first day
    SimpleFIN Bridge returns, so it starts before the cursor, never after.

    Args:
        state: The state from the last sync.
        now: The current time.
        account_id: Only look at this account's cursor.
        overlap: How far before each cursor to start.

    Returns:
        The first day, and whether it was cut to the limit.
    """
    limit = (now - dt.timedelta(days=MAX_RANGE_DAYS - 1)).astimezone(dt.UTC).date()
    accounts = state.accounts
    if account_id is not None:
        accounts = {k: v for k, v in accounts.items() if k == account_id}
    if not accounts:
        return limit, False
    start = min(
        (s.cursor - overlap).astimezone(dt.UTC).date() for s in accounts.values()
    )
    # The overlap is extra cover, so only a cursor itself past the limit is a gap
    gap = any(s.cursor.astimezone(dt.UTC).date() < limit for s in accounts.values())
    return max(start, limit), gap


def merge(
    state: SyncState,
    account_set: AccountSet,
    *,
    now: dt.datetime,
    first_cursor: dt.datetime,
    overlap: dt.timedelta = DEFAULT_OVERLAP,
) -> SyncResult:
    """Find the new transactions in a response and update the state.

    Args:
        state: The state from the last sync.
        account_set: The response to merge.
        now: When the request was made.
        first_cursor: The cursor for an account that isn't in the state yet.
            It's where the request for that account started.
        overlap: How far before each cursor the next sync will start. The
            state forgets older transaction IDs. If it's larger than the
            state's, the difference takes effect from the following sync.

    Returns:
        The result, holding the new state.

    Raises:
        ValueError: A posted transaction has no ID, so it can't be deduplicated.
    """
    accounts = dict(state.accounts)
    new: list[tuple[str, Transaction]] = []
    pending: list[tuple[str, Transaction]] = []
    for account in account_set.accounts:
        previous = state.accounts.get(account.id)
        cursor = previous.cursor if previous else first_cursor
        seen = dict(previous.seen) if previous else {}
        for txn in account.transactions:
            if txn.pending or txn.posted is None:
                pending.append((account.id, txn))
                continue
            if txn.id is None:
                raise ValueError(f"A transaction in account {account.id} has no ID")
            # An account is fetched from the earliest account's window, so
            # skip what's older than its own, which it has already covered
            # IDs older than the state's overlap are forgotten, so a larger
            # overlap can't bring them back as new
            if previous and txn_time(txn) < previous.cursor - min(
                overlap, state.overlap
            ):
                continue
            if txn.id in seen:
                continue
            seen[txn.id] = txn_time(txn)
            new.append((account.id, txn))
            cursor = max(cursor, txn.posted)
        # Without errors, nothing is missing, so the cursor can catch up to now
        # even when the account had nothing new. With them, it only follows data.
        # The state saves whole seconds, so drop the rest here; otherwise a
        # saved cursor moves back and lets a forgotten ID return as new
        if not account_set.errors:
            cursor = max(cursor, now.replace(microsecond=0))
        # An ID older than the next window can't come back, so drop it
        floor = cursor - overlap
        accounts[account.id] = AccountState(
            cursor=cursor, seen={k: v for k, v in seen.items() if v >= floor}
        )
    new.sort(key=lambda p: (p[1].posted, p[0], p[1].id))
    return SyncResult(
        new=tuple(new),
        pending=tuple(pending),
        accounts=account_set.accounts,
        errors=account_set.errors,
        state=SyncState(accounts=accounts, overlap=overlap),
    )
