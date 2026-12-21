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

    def _get_account_set(self, params: dict[str, str | int]):
        response = self.client.get(
            "/accounts", params={**params, "version": PROTOCOL_VERSION}
        )
        response.raise_for_status()
        return response.json()

    @ensure_client_initialized
    def get_accounts(self):
        return self._get_account_set({"balances-only": 1})["accounts"]

    @ensure_client_initialized
    def get_account(self, account_id: str):
        accounts = self._get_account_set({"account": account_id, "balances-only": 1})[
            "accounts"
        ]
        return accounts[0] if accounts else None

    @ensure_client_initialized
    def get_transactions(
        self, account_id: str | None, start_date: dt.date, pending: bool = False
    ):
        """Retrieve transactions for one account, or all accounts if the ID is None."""
        start_dt = dt.datetime.combine(start_date, dt.datetime.min.time())
        params: dict[str, str | int] = {}
        if account_id is not None:
            params["account"] = account_id
        params["start-date"] = int(start_dt.timestamp())
        if pending:
            params["pending"] = 1

        # Include errors & holdings?

        return self._get_account_set(params)

    @ensure_client_initialized
    def get_info(self):
        response = self.client.get("/info")
        response.raise_for_status()
        return response.json()
