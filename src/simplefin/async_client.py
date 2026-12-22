import asyncio
import datetime as dt
from types import TracebackType
from typing import Any, Self

import httpx

from simplefin._retry import RETRY_EXCEPTIONS, plan_retry
from simplefin.client import (
    DEFAULT_TIMEOUT,
    _access_url_from_claim,
    _accounts_params,
    _claim_url,
    _client_options,
    _log_retry,
    _parse_accounts,
    ensure_client_initialized,
)
from simplefin.models import Account, AccountSet


class AsyncSimpleFINClient:
    """An asynchronous client for the SimpleFIN Bridge API.

    It has the same methods as `SimpleFINClient`, as coroutines, and raises the
    same exceptions. Use it as an async context manager, or call `aclose`, to
    close its HTTP connection when you're done.

    Args:
        access_url: The Access URL from `get_access_url`, including its
            credentials. Requests raise `ClientNotInitializedError` without one.
        http_client: An `httpx.AsyncClient` to send requests with, instead of
            one created from `access_url`, which is then ignored. It must
            already have the Access URL as its base URL and its credentials as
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
        http_client: httpx.AsyncClient | None = None,
        retries: int = 0,
    ):
        if retries < 0:
            raise ValueError("retries must not be negative")
        self.retries = retries
        if http_client is None:
            http_client = httpx.AsyncClient(**_client_options(access_url))
            self._owns_client = True
        else:
            self._owns_client = False
        self.client: httpx.AsyncClient = http_client
        """The `httpx.AsyncClient` that sends requests."""
        self.errors: list[str] = []
        """The errors SimpleFIN reported in the last accounts or transactions
        response, such as a connection that needs re-authenticating, whose data
        may be missing or out of date. Each is also logged as a warning."""

    async def aclose(self) -> None:
        """Close the HTTP client if this instance created it."""
        if self._owns_client:
            await self.client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    @staticmethod
    async def get_access_url(
        setup_token: str, *, http_client: httpx.AsyncClient | None = None
    ) -> str:
        """Claim the Access URL for a setup token.

        A setup token can only be claimed once, so store the Access URL
        securely.

        Args:
            setup_token: The setup token from SimpleFIN Bridge.
            http_client: An `httpx.AsyncClient` to send the claim request with.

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
            async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as claim_client:
                response = await claim_client.post(claim_url)
        else:
            response = await http_client.post(claim_url)
        return _access_url_from_claim(response)

    async def _get(self, path: str, **kwargs: Any) -> httpx.Response:
        """GET a path, retrying transient failures up to `retries` times.

        Returns the last response if every try gets a retryable status, so the
        caller raises the error as it would without retries.
        """
        for attempt in range(self.retries + 1):
            try:
                response = await self.client.get(path, **kwargs)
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
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover

    async def _get_accounts_response(self, params: dict[str, str | int]) -> AccountSet:
        """Request /accounts, recording and logging the errors it reports."""
        account_set = _parse_accounts(await self._get("/accounts", params=params))
        self.errors = list(account_set.errors)
        return account_set

    @ensure_client_initialized
    async def get_accounts(self) -> list[Account]:
        """Get every account, with its balance but no transactions.

        Returns:
            The accounts.

        Raises:
            UnexpectedResponseError: The response can't be read as SimpleFIN
                data.
        """
        resp = await self._get_accounts_response(_accounts_params(balances_only=True))
        return list(resp.accounts)

    @ensure_client_initialized
    async def get_account(self, account_id: str) -> Account | None:
        """Get one account, with its balance but no transactions.

        Args:
            account_id: The account's ID, such as `ACT-...`.

        Returns:
            The account, or None if there's no account with that ID.

        Raises:
            UnexpectedResponseError: The response can't be read as SimpleFIN
                data.
        """
        resp = await self._get_accounts_response(
            _accounts_params(account_id, balances_only=True)
        )
        return resp.accounts[0] if resp.accounts else None

    @ensure_client_initialized
    async def get_transactions(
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
        return await self._get_accounts_response(params)

    @ensure_client_initialized
    async def get_info(self) -> dict[str, Any]:
        """Get the server's information, such as the protocol versions it supports.

        Returns:
            The server's response, such as `{"versions": ["1.0"]}`.
        """
        response = await self._get("/info")
        response.raise_for_status()
        return response.json()
