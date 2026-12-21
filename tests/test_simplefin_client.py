import base64
import datetime as dt
import json

import httpx
import pytest
import pytest_httpx

from simplefin.client import (
    ClientNotInitializedError,
    InvalidSetupTokenError,
    SimpleFINClient,
    SimpleFINError,
)


def test_get_access_url(httpx_mock: pytest_httpx.HTTPXMock):
    claim_url = "https://mock-simplefin/claim"
    setup_token = base64.b64encode(claim_url.encode("utf-8")).decode("utf-8")
    access_url = "https://mock-simplefin/access"

    httpx_mock.add_response(method="POST", url=claim_url, text=access_url)

    result = SimpleFINClient.get_access_url(setup_token)
    assert result == access_url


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
        url=f"{access_url}/accounts?balances-only=1",
        json=accounts_response,
    )

    accounts = client.get_accounts()
    assert len(accounts) == 2
    assert accounts[0]["name"] == "SimpleFIN Savings"
    assert accounts[1]["name"] == "SimpleFIN Checking"


def test_get_account(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    account_id = "Demo Savings"
    with open("tests/fixtures/account.json") as f:
        account_response = json.load(f)

    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?account={account_id}&balances-only=1",
        json=account_response,
    )

    account = client.get_account(account_id)
    assert account["name"] == "SimpleFIN Savings"
    assert account["id"] == account_id


def test_get_transactions(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    account_id = "Demo Savings"
    start_date = dt.date(2025, 1, 9)
    with open("tests/fixtures/transactions.json") as f:
        transactions_response = json.load(f)

    httpx_mock.add_response(
        method="GET",
        url=f"{access_url}/accounts?account={account_id}&start-date={int(dt.datetime.combine(start_date, dt.time.min).timestamp())}",
        json=transactions_response,
    )

    resp = client.get_transactions(account_id, start_date)
    assert len(resp["accounts"]) == 1
    assert len(resp["accounts"][0]["transactions"]) == 4
    assert type(resp["accounts"][0]["transactions"][0]["posted"]) is int
    # assert transactions[0]["payee"] == "John's Fishin Shack"
    # assert transactions[1]["payee"] == "Grocery store"


def test_get_info(httpx_mock: pytest_httpx.HTTPXMock):
    access_url = "https://mock-simplefin/access"
    client = SimpleFINClient(access_url=access_url)
    with open("tests/fixtures/info.json") as f:
        info_response = json.load(f)

    httpx_mock.add_response(method="GET", url=f"{access_url}/info", json=info_response)

    info = client.get_info()
    assert info["versions"] == ["1.0"]


def test_uninitialized_client_raises():
    client = SimpleFINClient()

    with pytest.raises(ClientNotInitializedError, match="Client not initialized"):
        client.get_accounts()


def test_exceptions_share_base_class():
    assert issubclass(ClientNotInitializedError, SimpleFINError)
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
