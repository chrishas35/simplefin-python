import datetime as dt
import logging
from base64 import b64decode
from functools import wraps
from types import TracebackType
from typing import Self

import httpx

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


def midnight_timestamp(date: dt.date, tz: dt.tzinfo | None = None) -> int:
    """Return the Unix timestamp for midnight at the start of a date.

    Midnight is in tz, or in the system time zone when tz is None. Either way,
    the daylight saving offset in effect on that date applies.
    """
    return int(dt.datetime.combine(date, dt.time.min, tzinfo=tz).timestamp())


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

    def _get_accounts_response(self, params: dict[str, str | int]) -> dict:
        """Request /accounts, recording and logging the errors it reports."""
        response = self.client.get("/accounts", params=params)
        response.raise_for_status()
        resp = response.json()
        self.errors = resp.get("errors", [])
        for error in self.errors:
            logger.warning("SimpleFIN error: %s", error)
        return resp

    @ensure_client_initialized
    def get_accounts(self):
        """Get every account, with its balance but no transactions."""
        resp = self._get_accounts_response(
            {"balances-only": 1, "version": PROTOCOL_VERSION}
        )
        return resp["accounts"]

    @ensure_client_initialized
    def get_account(self, account_id: str):
        """Get one account, with its balance but no transactions.

        Returns None if there's no account with that ID.

        Args:
            account_id: The account's ID, such as `ACT-...`.
        """
        resp = self._get_accounts_response(
            {"account": account_id, "balances-only": 1, "version": PROTOCOL_VERSION}
        )
        accounts = resp["accounts"]
        return accounts[0] if accounts else None

    @ensure_client_initialized
    def get_transactions(
        self,
        account_id: str | None = None,
        *,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        pending: bool = False,
        tz: dt.tzinfo | None = None,
    ):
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

        Raises:
            ValueError: `end_date` is before `start_date`.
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
    def get_holdings(self, account_id: str | None = None):
        """Return account IDs and the holdings reported for each account."""
        # Balance-only responses may omit investment positions.
        params: dict[str, str | int] = {"version": PROTOCOL_VERSION}
        if account_id is not None:
            params["account"] = account_id
        accounts = self._get_accounts_response(params)["accounts"]
        return {
            account["id"]: account.get("holdings") or []
            for account in accounts
            if account_id is None or account["id"] == account_id
        }

    @ensure_client_initialized
    def get_info(self):
        """Get the server's information, such as the protocol versions it supports."""
        response = self.client.get("/info")
        response.raise_for_status()
        return response.json()
