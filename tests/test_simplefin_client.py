import base64
import datetime as dt
import json
import logging
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_httpx

from simplefin.client import (
    ClientNotInitializedError,
    InvalidSetupTokenError,
    SimpleFINClient,
    SimpleFINError,
    UnexpectedResponseError,
)
from simplefin.models import Account, AccountSet, ServerInfo


def test_get_access_url(httpx_mock: pytest_httpx.HTTPXMock):
    claim_url = "https://mock-simplefin/claim"
    setup_token = base64.b64encode(claim_url.encode("utf-8")).decode("utf-8")
    access_url = "https://mock-simplefin/access"

    httpx_mock.add_response(method="POST", url=claim_url, text=access_url)

    result = SimpleFINClient.get_access_url(setup_token)
    assert result == access_url

    request = httpx_mock.get_request()
    assert request is not None
    assert request.extensions["timeout"] == httpx.Timeout(30).as_dict()


def test_get_access_url_uses_provided_client(httpx_mock: pytest_httpx.HTTPXMock):
    claim_url = "https://mock-simplefin/claim"
    setup_token = base64.b64encode(claim_url.encode("utf-8")).decode("utf-8")
    access_url = "https://mock-simplefin/access"
    httpx_mock.add_response(method="POST", url=claim_url, text=access_url)

    with httpx.Client(timeout=2.5) as http_client:
        result = SimpleFINClient.get_access_url(setup_token, http_client=http_client)
        # The caller owns the client, so it stays open
        assert not http_client.is_closed

    assert result == access_url
    request = httpx_mock.get_request()
    assert request is not None
    assert request.extensions["timeout"] == httpx.Timeout(2.5).as_dict()


def test_get_access_url_invalid_token(httpx_mock: pytest_httpx.HTTPXMock):
    claim_url = "https://mock-simplefin/claim"
    setup_token = base64.b64encode(claim_url.encode("utf-8")).decode("utf-8")

    httpx_mock.add_response(method="POST", url=claim_url, status_code=403)

    with pytest.raises(InvalidSetupTokenError, match="Invalid setup token"):
        SimpleFINClient.get_access_url(setup_token)


def test_get_accounts(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    with open("tests/fixtures/accounts.json") as f:
        accounts_response = json.load(f)

    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?balances-only=1&version=1",
        json=accounts_response,
    )

    accounts = client.get_accounts()
    assert [type(a) for a in accounts] == [Account, Account]
    assert accounts[0].name == "SimpleFIN Savings"
    assert accounts[0].balance == Decimal("114125.50")
    assert accounts[1].name == "SimpleFIN Checking"
    assert accounts[1].raw == accounts_response["accounts"][1]


def test_get_account(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    account_id = "Demo Savings"
    with open("tests/fixtures/account.json") as f:
        account_response = json.load(f)

    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?account={account_id}&balances-only=1&version=1",
        json=account_response,
    )

    account = client.get_account(account_id)
    assert account is not None
    assert account.name == "SimpleFIN Savings"
    assert account.id == account_id


def test_get_account_not_found(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?account=Missing&balances-only=1&version=1",
        json={"errors": [], "accounts": []},
    )

    assert client.get_account("Missing") is None


def test_get_transactions(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    account_id = "Demo Savings"
    start_date = dt.date(2025, 1, 9)
    with open("tests/fixtures/transactions.json") as f:
        transactions_response = json.load(f)

    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?account={account_id}&start-date=1736402400&version=1",
        json=transactions_response,
    )

    resp = client.get_transactions(
        account_id, start_date=start_date, tz=ZoneInfo("America/Chicago")
    )
    assert len(resp.accounts) == 1
    transactions = resp.accounts[0].transactions
    assert len(transactions) == 4
    assert transactions[0].posted == dt.datetime(2025, 1, 10, 8, tzinfo=dt.UTC)
    assert transactions[0].payee == "John's Fishin Shack"
    assert transactions[1].payee == "Grocery store"
    # The original response is kept, so it can be passed on unchanged
    assert resp.raw == transactions_response


def test_get_transactions_for_all_accounts(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?version=1",
        json={"errors": [], "accounts": []},
    )

    resp = client.get_transactions()

    assert resp == AccountSet(accounts=())
    assert resp.raw == {"errors": [], "accounts": []}


@pytest.mark.parametrize(
    "response",
    [
        [],
        {"errors": [], "accounts": [{"name": "No ID"}]},
        {"errors": [], "accounts": [{"id": None, "name": "Null ID"}]},
        {"errors": [], "accounts": [{"id": 1, "name": "Numeric ID"}]},
        {"errors": [], "accounts": ["Demo Savings"]},
        {"errors": [], "accounts": [{"id": "Demo Savings", "balance": "lots"}]},
        {"errors": [], "accounts": [{"id": "Demo Savings", "balance-date": "today"}]},
    ],
    ids=[
        "not-an-object",
        "account-without-id",
        "account-null-id",
        "account-numeric-id",
        "account-not-an-object",
        "balance",
        "date",
    ],
)
def test_unexpected_response_raises(
    httpx_mock: pytest_httpx.HTTPXMock, response: dict | list
):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET", url=f"{access_url}/accounts?version=1", json=response
    )

    with pytest.raises(UnexpectedResponseError, match="unexpected response"):
        client.get_transactions()


def test_get_transactions_errors_are_in_the_result(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?version=1",
        json={"errors": ERRORS, "accounts": []},
    )

    assert client.get_transactions().errors == tuple(ERRORS)


@pytest.mark.parametrize(
    "response",
    [{}, {"errors": None, "accounts": None}],
    ids=["omitted", "null"],
)
def test_missing_accounts_and_errors_are_empty(
    httpx_mock: pytest_httpx.HTTPXMock, response: dict
):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET", url=f"{access_url}/accounts?version=1", json=response
    )

    assert client.get_transactions() == AccountSet()
    assert client.errors == []


def test_invalid_json_is_not_wrapped(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET", url=f"{access_url}/accounts?version=1", text="not json"
    )

    with pytest.raises(json.JSONDecodeError):
        client.get_transactions()


ERRORS = ["Connection to Example Bank may need attention"]


@pytest.mark.parametrize(
    "query, call",
    [
        ("balances-only=1&version=1", lambda c: c.get_accounts()),
        (
            "account=Demo%20Savings&balances-only=1&version=1",
            lambda c: c.get_account("Demo Savings"),
        ),
        ("version=1", lambda c: c.get_transactions()),
    ],
    ids=["get_accounts", "get_account", "get_transactions"],
)
def test_server_errors_are_recorded_and_logged(
    httpx_mock: pytest_httpx.HTTPXMock, caplog: pytest.LogCaptureFixture, query, call
):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?{query}",
        json={"errors": ERRORS, "accounts": []},
    )

    with caplog.at_level(logging.WARNING, logger="simplefin.client"):
        call(client)

    assert client.errors == ERRORS
    assert caplog.messages == [f"SimpleFIN error: {ERRORS[0]}"]


def test_errors_reflect_the_last_response(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    assert client.errors == []
    url = f"{access_url}/accounts?balances-only=1&version=1"
    httpx_mock.add_response(
        method="GET", url=url, json={"errors": ERRORS, "accounts": []}
    )
    # The errors list is required by the protocol, but tolerate servers that omit it
    httpx_mock.add_response(method="GET", url=url, json={"accounts": []})

    client.get_accounts()
    client.get_accounts()

    assert client.errors == []


@pytest.mark.parametrize(
    "zone, start_date, end_date, start, end",
    [
        # end is local midnight after end_date, since end_date is inclusive
        (
            "America/Chicago",
            dt.date(2025, 1, 1),
            dt.date(2025, 1, 10),
            1735711200,  # 2025-01-01T06:00:00Z
            1736575200,  # 2025-01-11T06:00:00Z
        ),
        (
            "Asia/Tokyo",
            dt.date(2025, 1, 1),
            dt.date(2025, 1, 10),
            1735657200,  # 2024-12-31T15:00:00Z
            1736521200,  # 2025-01-10T15:00:00Z
        ),
        # Chicago observes daylight saving time, so July is UTC-5
        (
            "America/Chicago",
            dt.date(2025, 7, 1),
            dt.date(2025, 7, 1),
            1751346000,  # 2025-07-01T05:00:00Z
            1751432400,  # 2025-07-02T05:00:00Z
        ),
    ],
)
def test_get_transactions_date_range(
    httpx_mock: pytest_httpx.HTTPXMock,
    zone: str,
    start_date: dt.date,
    end_date: dt.date,
    start: int,
    end: int,
):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?start-date={start}&end-date={end}&version=1",
        json={"errors": [], "accounts": []},
    )

    client.get_transactions(start_date=start_date, end_date=end_date, tz=ZoneInfo(zone))


def test_get_transactions_end_date_only(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    end = 1736575200  # 2025-01-11 midnight US Central
    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?account=Demo%20Savings&end-date={end}&version=1",
        json={"errors": [], "accounts": []},
    )

    client.get_transactions(
        "Demo Savings", end_date=dt.date(2025, 1, 10), tz=ZoneInfo("America/Chicago")
    )


def test_get_transactions_rejects_end_before_start():
    client = SimpleFINClient(access_url="https://mock-simplefin/access")

    with pytest.raises(ValueError, match="end_date must not be before start_date"):
        client.get_transactions(
            start_date=dt.date(2025, 1, 10), end_date=dt.date(2025, 1, 9)
        )


def test_get_transactions_dates_are_keyword_only():
    client = SimpleFINClient(access_url="https://mock-simplefin/access")

    with pytest.raises(TypeError):
        client.get_transactions("Demo Savings", dt.date(2025, 1, 9))  # type: ignore[misc]


def test_get_info(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    with open("tests/fixtures/info.json") as f:
        info_response = json.load(f)

    httpx_mock.add_response(method="GET", url=f"{access_url}/info", json=info_response)

    info = client.get_info()
    assert info == ServerInfo(versions=("1.0",))
    assert info.raw == info_response


def test_get_info_unexpected_response(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    httpx_mock.add_response(method="GET", url=f"{access_url}/info", json=["1.0"])

    with pytest.raises(UnexpectedResponseError, match="unexpected response"):
        client.get_info()


def test_access_url_credentials_sent_as_basic_auth(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    # Percent-encoded userinfo is decoded before it's sent
    client = SimpleFINClient(access_url="https://us%40er:p%3Ass@mock-simplefin/access")
    httpx_mock.add_response(
        method="GET", url="https://mock-simplefin/access/info", json={}
    )

    client.get_info()

    request = httpx_mock.get_request()
    assert request is not None
    assert request.url.userinfo == b""
    credentials = base64.b64encode(b"us@er:p:ss").decode("ascii")
    assert request.headers["Authorization"] == f"Basic {credentials}"


def test_uses_provided_http_client(httpx_mock: pytest_httpx.HTTPXMock):
    http_client = httpx.Client(base_url="https://mock-simplefin/access")
    client = SimpleFINClient(http_client=http_client)
    httpx_mock.add_response(
        method="GET", url="https://mock-simplefin/access/info", json={}
    )

    client.get_info()

    assert client.client is http_client


def test_http_errors_do_not_leak_credentials(httpx_mock: pytest_httpx.HTTPXMock):
    client = SimpleFINClient(access_url="https://user:secret@mock-simplefin/access")
    httpx_mock.add_response(
        method="GET", url="https://mock-simplefin/access/info", status_code=500
    )

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        client.get_info()

    assert "secret" not in str(exc_info.value)
    assert "secret" not in str(exc_info.value.request.url)


def test_uninitialized_client_raises():
    client = SimpleFINClient()

    with pytest.raises(ClientNotInitializedError, match="Client not initialized"):
        client.get_accounts()


def test_exceptions_share_base_class():
    assert issubclass(ClientNotInitializedError, SimpleFINError)
    assert issubclass(UnexpectedResponseError, SimpleFINError)
    assert issubclass(InvalidSetupTokenError, SimpleFINError)


def test_close_releases_owned_http_client():
    client = SimpleFINClient()

    client.close()
    client.close()

    assert client.client.is_closed


def test_context_manager_closes_owned_http_client():
    with SimpleFINClient() as client:
        assert not client.client.is_closed

    assert client.client.is_closed


def test_context_manager_closes_owned_http_client_on_error():
    client = SimpleFINClient()

    with pytest.raises(RuntimeError, match="example"), client as entered:
        assert entered is client
        raise RuntimeError("example")

    assert client.client.is_closed


def test_injected_http_client_remains_open():
    with httpx.Client() as http_client:
        with SimpleFINClient(http_client=http_client) as client:
            assert client.client is http_client

        client.close()
        assert not http_client.is_closed
