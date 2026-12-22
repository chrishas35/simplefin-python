import dataclasses
import datetime as dt
import json
import logging
from base64 import b64decode
from decimal import InvalidOperation
from functools import wraps
from types import TracebackType
from typing import Any, Self

import httpx

from simplefin.models import Account, AccountSet
from simplefin.sync import (
    DEFAULT_OVERLAP,
    SyncResult,
    SyncState,
    merge,
    window_start,
)

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30

# The server picks the protocol version when a request doesn't name one, and
# version 2 changes the response shape, so ask for the version 1 shape we parse
PROTOCOL_VERSION = 1


class SimpleFINError(Exception):
    """Base class for errors raised by the SimpleFIN client."""


class ClientNotInitializedError(SimpleFINError):
    """Raised when a request is made without an access URL."""


class InvalidSetupTokenError(SimpleFINError):
    """Raised when a setup token is rejected while claiming an access URL."""


class UnexpectedResponseError(SimpleFINError):
    """Raised when a response can't be read as SimpleFIN data, such as an
    account with no ID or a balance that isn't a number."""


def midnight_timestamp(date: dt.date, tz: dt.tzinfo | None = None) -> int:
    """Return the Unix timestamp for midnight at the start of a date.

    Midnight is in tz, or in the system time zone when tz is None. Either way,
    the daylight saving offset in effect on that date applies.
    """
    return int(dt.datetime.combine(date, dt.time.min, tzinfo=tz).timestamp())


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def ensure_client_initialized(func):
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        # httpx.URL is always truthy, so check its string form
        if not self.client or not str(self.client.base_url):
            raise ClientNotInitializedError(
                "Client not initialized. Be sure you pass an access_url when initializing the client."
            )
        return func(self, *args, **kwargs)

    return wrapper


class SimpleFINClient:
    """A client for the SimpleFIN Bridge API.

    Use it as a context manager, or call `close`, to close its HTTP connection
    when you're done.

    Args:
        access_url: The Access URL from `get_access_url`, including its
            credentials. Requests raise `ClientNotInitializedError` without one.
        http_client: An `httpx.Client` to send requests with, instead of one
            created from `access_url`, which is then ignored. It must already
            have the Access URL as its base URL and its credentials as
            authentication, and you are responsible for closing it.
    """

    def __init__(
        self,
        access_url: str | None = None,
        http_client: httpx.Client | None = None,
    ):
        if http_client is None:
            # Keep the access URL's credentials out of request URLs, so they
            # can't leak into exception messages, tracebacks, or logs
            url = httpx.URL(access_url or "")
            auth = httpx.BasicAuth(url.username, url.password) if url.username else None
            http_client = httpx.Client(
                base_url=url.copy_with(userinfo=b""),
                auth=auth,
                timeout=DEFAULT_TIMEOUT,
            )
            self._owns_client = True
        else:
            self._owns_client = False
        self.client: httpx.Client = http_client
        """The `httpx.Client` that sends requests."""
        self.errors: list[str] = []
        """The errors SimpleFIN reported in the last accounts or transactions
        response, such as a connection that needs re-authenticating, whose data
        may be missing or out of date. Each is also logged as a warning."""

    def close(self) -> None:
        """Close the HTTP client if this instance created it."""
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @staticmethod
    def get_access_url(
        setup_token: str, *, http_client: httpx.Client | None = None
    ) -> str:
        """Claim the Access URL for a setup token.

        A setup token can only be claimed once, so store the Access URL
        securely.

        Args:
            setup_token: The setup token from SimpleFIN Bridge.
            http_client: An `httpx.Client` to send the claim request with.

        Returns:
            The Access URL, including its credentials.

        Raises:
            InvalidSetupTokenError: The setup token was rejected, for example
                because it was already claimed.
            ValueError: The setup token isn't valid base64.
            httpx.HTTPStatusError: The server returned another error status.
        """
        claim_url = b64decode(setup_token).decode("utf-8")
        if http_client is None:
            response = httpx.post(claim_url, timeout=DEFAULT_TIMEOUT)
        else:
            response = http_client.post(claim_url)

        if response.status_code == 403:
            raise InvalidSetupTokenError("Invalid setup token")
        else:
            response.raise_for_status()

        access_url = response.text
        return access_url

    def _get_accounts_response(self, params: dict[str, str | int]) -> AccountSet:
        """Request /accounts, recording and logging the errors it reports."""
        response = self.client.get("/accounts", params=params)
        response.raise_for_status()
        try:
            account_set = AccountSet.from_dict(response.json())
        # json.JSONDecodeError is a ValueError, but leave it to the caller
        except json.JSONDecodeError:
            raise
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            InvalidOperation,
        ) as e:
            raise UnexpectedResponseError(
                f"The SimpleFIN server returned an unexpected response: {e!r}"
            ) from e
        self.errors = list(account_set.errors)
        for error in self.errors:
            logger.warning("SimpleFIN error: %s", error)
        return account_set

    @ensure_client_initialized
    def get_accounts(self) -> list[Account]:
        """Get every account, with its balance but no transactions.

        Returns:
            The accounts.

        Raises:
            UnexpectedResponseError: The response can't be read as SimpleFIN
                data.
        """
        resp = self._get_accounts_response(
            {"balances-only": 1, "version": PROTOCOL_VERSION}
        )
        return list(resp.accounts)

    @ensure_client_initialized
    def get_account(self, account_id: str) -> Account | None:
        """Get one account, with its balance but no transactions.

        Args:
            account_id: The account's ID, such as `ACT-...`.

        Returns:
            The account, or None if there's no account with that ID.

        Raises:
            UnexpectedResponseError: The response can't be read as SimpleFIN
                data.
        """
        resp = self._get_accounts_response(
            {"account": account_id, "balances-only": 1, "version": PROTOCOL_VERSION}
        )
        return resp.accounts[0] if resp.accounts else None

    @ensure_client_initialized
    def get_transactions(
        self,
        account_id: str | None = None,
        *,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        pending: bool = False,
        tz: dt.tzinfo | None = None,
    ) -> AccountSet:
        """Retrieve transactions for one account, or all accounts if the ID is None.

        SimpleFIN Bridge selects transactions by when they happened, not when
        they posted, and limits each request to 90 days.

        Args:
            account_id: The account's ID, or None for all accounts.
            start_date: The first day to include, in `tz`. Omit both dates to
                use the server's default range.
            end_date: The last day to include, in `tz`.
            pending: Whether to include pending transactions, when the server
                supports them.
            tz: The time zone the dates are in. Defaults to the system time
                zone.

        Returns:
            The accounts, each with its transactions in the range, and the
                errors SimpleFIN reported.

        Raises:
            ValueError: `end_date` is before `start_date`.
            UnexpectedResponseError: The response can't be read as SimpleFIN
                data.
        """
        if start_date is not None and end_date is not None and end_date < start_date:
            raise ValueError("end_date must not be before start_date")

        params: dict[str, str | int] = {"version": PROTOCOL_VERSION}
        if account_id is not None:
            params["account"] = account_id
        if start_date is not None:
            params["start-date"] = midnight_timestamp(start_date, tz)
        if end_date is not None:
            # SimpleFIN's end-date is exclusive, so end at the following midnight
            params["end-date"] = midnight_timestamp(end_date + dt.timedelta(days=1), tz)
        if pending:
            params["pending"] = 1
        return self._get_accounts_response(params)

    @ensure_client_initialized
    def sync(
        self,
        state: SyncState | None = None,
        *,
        account_id: str | None = None,
        overlap: dt.timedelta = DEFAULT_OVERLAP,
        include_pending: bool = False,
    ) -> SyncResult:
        """Get the transactions posted since the last sync, without repeats.

        You keep the state: pass the `state` from the last result, or None for
        the first sync, and store the new one. Each sync fetches from `overlap`
        before the oldest account's cursor, which is the newest transaction
        seen in it, and drops the transactions the state has seen. The first
        sync, and the first time an account appears, fetch the last 90 days,
        which is as far back as SimpleFIN Bridge goes.

        A sync makes one request, plus one for each account that's new to the
        state when the request didn't start far enough back for it. SimpleFIN
        Bridge limits how many requests you can make in a day. If that second
        request doesn't return the account, the account is left out of the
        result and the state, and the next sync tries again. Look in `errors`
        for why.

        Pending transactions are never added to the state, and don't move a
        cursor. Ask for them with `include_pending` and they come back in
        `pending`, to replace the ones you stored. A transaction that posts
        later is new then, possibly with a different ID.

        Args:
            state: The state from the last sync, or None for the first.
            account_id: Sync only this account, or None for all accounts.
            overlap: How far before a cursor to start fetching. Raise it if
                your institutions post transactions late. The state forgets
                transaction IDs older than the overlap, so a larger one takes
                full effect from the sync after next: until then, a
                transaction older than the previous overlap is skipped.
            include_pending: Whether to ask for pending transactions.

        Returns:
            The new transactions, the pending ones, and the state to store.

        Raises:
            ValueError: `overlap` is negative.
            UnexpectedResponseError: The response can't be read as SimpleFIN
                data, or has a posted transaction with no ID.
        """
        if overlap < dt.timedelta(0):
            raise ValueError("overlap must not be negative")
        if state is None:
            state = SyncState()
        now = utcnow()
        start, truncated = window_start(
            state, now, account_id=account_id, overlap=overlap
        )
        earliest, _ = window_start(SyncState(), now)
        kwargs: dict[str, Any] = {"pending": include_pending, "tz": dt.UTC}
        account_set = self.get_transactions(account_id, start_date=start, **kwargs)
        errors = list(account_set.errors)
        accounts: list[Account] = []
        for account in account_set.accounts:
            if start > earliest and account.id not in state.accounts:
                # An account the state hasn't seen needs the whole range
                again = self.get_transactions(account.id, start_date=earliest, **kwargs)
                errors.extend(e for e in again.errors if e not in errors)
                full = next((a for a in again.accounts if a.id == account.id), None)
                # Without its full range, leave it out so the next sync tries
                # again, rather than starting its cursor at recent data
                if full is None:
                    continue
                account = full
            accounts.append(account)
        try:
            result = merge(
                state,
                AccountSet(accounts=tuple(accounts), errors=tuple(errors)),
                now=now,
                first_cursor=dt.datetime.combine(earliest, dt.time.min, dt.UTC),
                overlap=overlap,
            )
        except ValueError as e:
            raise UnexpectedResponseError(
                f"The SimpleFIN server returned an unexpected response: {e}"
            ) from e
        return dataclasses.replace(result, truncated=truncated)

    @ensure_client_initialized
    def get_info(self) -> dict[str, Any]:
        """Get the server's information, such as the protocol versions it supports.

        Returns:
            The server's response, such as `{"versions": ["1.0"]}`.
        """
        response = self.client.get("/info")
        response.raise_for_status()
        return response.json()
