import datetime as dt
import logging
from base64 import b64decode
from functools import wraps

import httpx

logger = logging.getLogger(__name__)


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
        self.client = http_client or httpx.Client(base_url=access_url or "", timeout=30)

    @staticmethod
    def get_access_url(setup_token: str):
        claim_url = b64decode(setup_token).decode("utf-8")
        response = httpx.post(claim_url)

        if response.status_code == 403:
            raise InvalidSetupTokenError("Invalid setup token")
        else:
            response.raise_for_status()

        access_url = response.text
        return access_url

    @ensure_client_initialized
    def get_accounts(self):
        response = self.client.get("/accounts", params={"balances-only": 1})
        response.raise_for_status()
        return response.json()["accounts"]

    @ensure_client_initialized
    def get_account(self, account_id: str):
        response = self.client.get(
            "/accounts", params={"account": account_id, "balances-only": 1}
        )
        response.raise_for_status()
        accounts = response.json()["accounts"]
        return accounts[0] if accounts else None

    @ensure_client_initialized
    def get_transactions(self, account_id: str, start_date: dt.date):
        start_dt = dt.datetime.combine(start_date, dt.datetime.min.time())
        response = self.client.get(
            "/accounts",
            params={"account": account_id, "start-date": int(start_dt.timestamp())},
        )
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
