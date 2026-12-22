import datetime as dt
import inspect
import json
import logging
import time
from base64 import b64decode
from decimal import InvalidOperation
from functools import wraps
from types import TracebackType
from typing import Any, Self

import httpx

from simplefin._retry import RETRY_EXCEPTIONS, plan_retry
from simplefin.models import Account, AccountSet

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


def _check_initialized(client: httpx.Client | httpx.AsyncClient) -> None:
    # httpx.URL is always truthy, so check its string form
    if not client or not str(client.base_url):
        raise ClientNotInitializedError(
            "Client not initialized. Be sure you pass an access_url when initializing the client."
        )


def ensure_client_initialized(func):
    """Raise `ClientNotInitializedError` before running a method that needs an
    access URL. Works on both plain and `async def` methods."""
    if inspect.iscoroutinefunction(func):

        @wraps(func)
        async def async_wrapper(self, *args, **kwargs):
            _check_initialized(self.client)
            return await func(self, *args, **kwargs)

        return async_wrapper

    @wraps(func)
    def wrapper(self, *args, **kwargs):
        _check_initialized(self.client)
        return func(self, *args, **kwargs)

    return wrapper


# The helpers below build requests and read responses for both
# `SimpleFINClient` and `AsyncSimpleFINClient`, so the two can't drift apart.


def _client_options(access_url: str | None) -> dict[str, Any]:
    """Return the `httpx` client arguments for an access URL."""
    # Keep the access URL's credentials out of request URLs, so they can't leak
    # into exception messages, tracebacks, or logs
    url = httpx.URL(access_url or "")
    auth = httpx.BasicAuth(url.username, url.password) if url.username else None
    return {
        "base_url": url.copy_with(userinfo=b""),
        "auth": auth,
        "timeout": DEFAULT_TIMEOUT,
    }


def _claim_url(setup_token: str) -> str:
    return b64decode(setup_token).decode("utf-8")


def _access_url_from_claim(response: httpx.Response) -> str:
    if response.status_code == 403:
        raise InvalidSetupTokenError("Invalid setup token")
    else:
        response.raise_for_status()
    return response.text


def _accounts_params(
    account_id: str | None = None,
    *,
    balances_only: bool = False,
    start_date: dt.date | None = None,
    end_date: dt.date | None = None,
    pending: bool = False,
    tz: dt.tzinfo | None = None,
) -> dict[str, str | int]:
    """Return the query parameters for /accounts."""
    if start_date is not None and end_date is not None and end_date < start_date:
        raise ValueError("end_date must not be before start_date")

    params: dict[str, str | int] = {}
    if account_id is not None:
        params["account"] = account_id
    if balances_only:
        params["balances-only"] = 1
    params["version"] = PROTOCOL_VERSION
    if start_date is not None:
        params["start-date"] = midnight_timestamp(start_date, tz)
    if end_date is not None:
        # SimpleFIN's end-date is exclusive, so end at the following midnight
        params["end-date"] = midnight_timestamp(end_date + dt.timedelta(days=1), tz)
    if pending:
        params["pending"] = 1
    return params


def _parse_accounts(response: httpx.Response) -> AccountSet:
    """Read an /accounts response, and log the errors it reports."""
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
    for error in account_set.errors:
        logger.warning("SimpleFIN error: %s", error)
    return account_set


def _log_retry(path: str, reason: str, attempt: int, retries: int, delay: float):
    # Log the path, not the URL, which isn't safe to share
    logger.warning(
        "GET %s failed (%s); retry %d of %d in %.1fs",
        path,
        reason,
        attempt + 1,
        retries,
        delay,
    )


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
        retries: How many times to retry a request that fails with a 429 or
            5xx status, or a timeout or network error, waiting longer each
            time. The default, 0, never retries. Retries only apply to the
            client's GET requests, and also apply when you pass `http_client`.

    Raises:
        ValueError: `retries` is negative.
    """

    def __init__(
        self,
        access_url: str | None = None,
        http_client: httpx.Client | None = None,
        retries: int = 0,
    ):
        if retries < 0:
            raise ValueError("retries must not be negative")
        self.retries = retries
        if http_client is None:
            http_client = httpx.Client(**_client_options(access_url))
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
        claim_url = _claim_url(setup_token)
        if http_client is None:
            response = httpx.post(claim_url, timeout=DEFAULT_TIMEOUT)
        else:
            response = http_client.post(claim_url)
        return _access_url_from_claim(response)

    def _get(self, path: str, **kwargs: Any) -> httpx.Response:
        """GET a path, retrying transient failures up to `retries` times.

        Returns the last response if every try gets a retryable status, so the
        caller raises the error as it would without retries.
        """
        for attempt in range(self.retries + 1):
            try:
                response = self.client.get(path, **kwargs)
            except RETRY_EXCEPTIONS as e:
                plan = plan_retry(attempt, self.retries, exc=e)
                if plan is None:
                    raise
            else:
                plan = plan_retry(attempt, self.retries, response=response)
                if plan is None:
                    return response
            delay, reason = plan
            _log_retry(path, reason, attempt, self.retries, delay)
            time.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover

    def _get_accounts_response(self, params: dict[str, str | int]) -> AccountSet:
        """Request /accounts, recording and logging the errors it reports."""
        account_set = _parse_accounts(self._get("/accounts", params=params))
        self.errors = list(account_set.errors)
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
        resp = self._get_accounts_response(_accounts_params(balances_only=True))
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
            _accounts_params(account_id, balances_only=True)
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
        params = _accounts_params(
            account_id, start_date=start_date, end_date=end_date, pending=pending, tz=tz
        )
        return self._get_accounts_response(params)

    @ensure_client_initialized
    def get_info(self) -> dict[str, Any]:
        """Get the server's information, such as the protocol versions it supports.

        Returns:
            The server's response, such as `{"versions": ["1.0"]}`.
        """
        response = self._get("/info")
        response.raise_for_status()
        return response.json()
