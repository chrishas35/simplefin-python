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
            self.client = httpx.Client(
                base_url=url.copy_with(userinfo=b""),
                auth=auth,
                timeout=DEFAULT_TIMEOUT,
            )
            self._owns_client = True
        else:
            self.client = http_client
            self._owns_client = False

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
    def get_access_url(setup_token: str, *, http_client: httpx.Client | None = None):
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

    @ensure_client_initialized
    def get_accounts(self):
        response = self.client.get(
            "/accounts", params={"balances-only": 1, "version": PROTOCOL_VERSION}
        )
        response.raise_for_status()
        return response.json()["accounts"]

    @ensure_client_initialized
    def get_account(self, account_id: str):
        response = self.client.get(
            "/accounts",
            params={
                "account": account_id,
                "balances-only": 1,
                "version": PROTOCOL_VERSION,
            },
        )
        response.raise_for_status()
        accounts = response.json()["accounts"]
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

        start_date and end_date are inclusive dates in tz, or in the system time
        zone when tz is None. Omit them to use the server's default range.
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
        response = self.client.get("/accounts", params=params)
        response.raise_for_status()

        # Include errors & holdings?

        resp = response.json()

        return resp

    @ensure_client_initialized
    def get_holdings(self, account_id: str | None = None):
        """Return account IDs and the holdings reported for each account."""
        accounts = (
            self.get_accounts()
            if account_id is None
            else [self.get_account(account_id)]
        )
        return {
            account["id"]: account.get("holdings") or []
            for account in accounts
            if account is not None
        }

    @ensure_client_initialized
    def get_info(self):
        response = self.client.get("/info")
        response.raise_for_status()
        return response.json()
