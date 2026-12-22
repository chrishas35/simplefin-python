import base64
import datetime as dt
import json
import logging
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_httpx

from simplefin import (
    AsyncSimpleFINClient,
    ClientNotInitializedError,
    InvalidSetupTokenError,
    SimpleFINClient,
    UnexpectedResponseError,
)
from simplefin.models import Account, AccountSet

# Run these tests with anyio's pytest plugin, which ships with httpx
pytestmark = pytest.mark.anyio

ACCESS_URL = "https://mock-simplefin/access"
CLAIM_URL = "https://mock-simplefin/claim"
SETUP_TOKEN = base64.b64encode(CLAIM_URL.encode("utf-8")).decode("utf-8")
ERRORS = ["Connection to Example Bank may need attention"]
EMPTY = {"errors": [], "accounts": []}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []

    async def record(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr("simplefin.async_client.asyncio.sleep", record)
    monkeypatch.setattr("simplefin._retry.random.random", lambda: 0.5)
    return recorded


async def test_get_access_url(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(method="POST", url=CLAIM_URL, text=ACCESS_URL)

    assert await AsyncSimpleFINClient.get_access_url(SETUP_TOKEN) == ACCESS_URL

    request = httpx_mock.get_request()
    assert request is not None
    assert request.extensions["timeout"] == httpx.Timeout(30).as_dict()


async def test_get_access_url_uses_provided_client(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(method="POST", url=CLAIM_URL, text=ACCESS_URL)

    async with httpx.AsyncClient(timeout=2.5) as http_client:
        result = await AsyncSimpleFINClient.get_access_url(
            SETUP_TOKEN, http_client=http_client
        )
        # The caller owns the client, so it stays open
        assert not http_client.is_closed

    assert result == ACCESS_URL
    request = httpx_mock.get_request()
    assert request is not None
    assert request.extensions["timeout"] == httpx.Timeout(2.5).as_dict()


async def test_get_access_url_invalid_token(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(method="POST", url=CLAIM_URL, status_code=403)

    with pytest.raises(InvalidSetupTokenError, match="Invalid setup token"):
        await AsyncSimpleFINClient.get_access_url(SETUP_TOKEN)


async def test_get_access_url_raises_other_statuses(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_response(method="POST", url=CLAIM_URL, status_code=503)

    with pytest.raises(httpx.HTTPStatusError):
        await AsyncSimpleFINClient.get_access_url(SETUP_TOKEN)

    # Claiming a setup token is never retried
    assert len(httpx_mock.get_requests()) == 1
    assert sleeps == []


async def test_get_accounts(httpx_mock: pytest_httpx.HTTPXMock):
    accounts_response = json.loads(Path("tests/fixtures/accounts.json").read_text())
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=1",
        json=accounts_response,
    )

    async with AsyncSimpleFINClient(ACCESS_URL) as client:
        accounts = await client.get_accounts()

    assert [type(a) for a in accounts] == [Account, Account]
    assert accounts[0].name == "SimpleFIN Savings"
    assert accounts[0].balance == Decimal("114125.50")
    assert accounts[1].raw == accounts_response["accounts"][1]


async def test_get_account(httpx_mock: pytest_httpx.HTTPXMock):
    account_response = json.loads(Path("tests/fixtures/account.json").read_text())
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?account=Demo%20Savings&balances-only=1&version=1",
        json=account_response,
    )
    client = AsyncSimpleFINClient(ACCESS_URL)

    account = await client.get_account("Demo Savings")

    assert account is not None
    assert account.name == "SimpleFIN Savings"
    assert account.id == "Demo Savings"


async def test_get_account_not_found(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?account=Missing&balances-only=1&version=1",
        json=EMPTY,
    )

    assert await AsyncSimpleFINClient(ACCESS_URL).get_account("Missing") is None


async def test_get_transactions(httpx_mock: pytest_httpx.HTTPXMock):
    transactions_response = json.loads(
        Path("tests/fixtures/transactions.json").read_text()
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?account=Demo%20Savings&start-date=1736402400&version=1",
        json=transactions_response,
    )
    client = AsyncSimpleFINClient(ACCESS_URL)

    resp = await client.get_transactions(
        "Demo Savings",
        start_date=dt.date(2025, 1, 9),
        tz=ZoneInfo("America/Chicago"),
    )

    transactions = resp.accounts[0].transactions
    assert len(transactions) == 4
    assert transactions[0].posted == dt.datetime(2025, 1, 10, 8, tzinfo=dt.UTC)
    assert resp.raw == transactions_response


async def test_get_transactions_sends_the_same_request_as_the_sync_client(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    httpx_mock.add_response(method="GET", json=EMPTY, is_reusable=True)
    kwargs = {
        "start_date": dt.date(2025, 1, 1),
        "end_date": dt.date(2025, 1, 10),
        "pending": True,
        "tz": ZoneInfo("Asia/Tokyo"),
    }

    SimpleFINClient(ACCESS_URL).get_transactions("Demo Savings", **kwargs)
    await AsyncSimpleFINClient(ACCESS_URL).get_transactions("Demo Savings", **kwargs)

    sync_request, async_request = httpx_mock.get_requests()
    assert async_request.url == sync_request.url
    assert "pending=1" in str(async_request.url)


async def test_get_transactions_for_all_accounts(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/accounts?version=1", json=EMPTY
    )

    resp = await AsyncSimpleFINClient(ACCESS_URL).get_transactions()

    assert resp == AccountSet(accounts=())
    assert resp.raw == EMPTY


async def test_get_transactions_rejects_end_before_start():
    client = AsyncSimpleFINClient(ACCESS_URL)

    with pytest.raises(ValueError, match="end_date must not be before start_date"):
        await client.get_transactions(
            start_date=dt.date(2025, 1, 10), end_date=dt.date(2025, 1, 9)
        )


async def test_get_transactions_dates_are_keyword_only():
    client = AsyncSimpleFINClient(ACCESS_URL)

    with pytest.raises(TypeError):
        await client.get_transactions("Demo Savings", dt.date(2025, 1, 9))  # type: ignore[misc]


@pytest.mark.parametrize(
    "response",
    [
        [],
        {"errors": [], "accounts": [{"name": "No ID"}]},
        {"errors": [], "accounts": [{"id": "Demo Savings", "balance": "lots"}]},
    ],
    ids=["not-an-object", "account-without-id", "balance"],
)
async def test_unexpected_response_raises(
    httpx_mock: pytest_httpx.HTTPXMock, response: dict | list
):
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/accounts?version=1", json=response
    )

    with pytest.raises(UnexpectedResponseError, match="unexpected response"):
        await AsyncSimpleFINClient(ACCESS_URL).get_transactions()


async def test_invalid_json_is_not_wrapped(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/accounts?version=1", text="not json"
    )

    with pytest.raises(json.JSONDecodeError):
        await AsyncSimpleFINClient(ACCESS_URL).get_transactions()


async def test_errors_are_recorded_and_logged(
    httpx_mock: pytest_httpx.HTTPXMock, caplog: pytest.LogCaptureFixture
):
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?version=1",
        json={"errors": ERRORS, "accounts": []},
    )
    client = AsyncSimpleFINClient(ACCESS_URL)
    assert client.errors == []

    with caplog.at_level(logging.WARNING, logger="simplefin.client"):
        result = await client.get_transactions()

    assert client.errors == ERRORS
    assert result.errors == tuple(ERRORS)
    assert caplog.messages == [f"SimpleFIN error: {ERRORS[0]}"]


async def test_errors_reflect_the_last_response(httpx_mock: pytest_httpx.HTTPXMock):
    url = f"{ACCESS_URL}/accounts?balances-only=1&version=1"
    httpx_mock.add_response(
        method="GET", url=url, json={"errors": ERRORS, "accounts": []}
    )
    httpx_mock.add_response(method="GET", url=url, json={"accounts": []})
    client = AsyncSimpleFINClient(ACCESS_URL)

    await client.get_accounts()
    await client.get_accounts()

    assert client.errors == []


async def test_get_info(httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/info", json={"versions": ["1.0"]}
    )

    assert (await AsyncSimpleFINClient(ACCESS_URL).get_info())["versions"] == ["1.0"]


async def test_access_url_credentials_sent_as_basic_auth(
    httpx_mock: pytest_httpx.HTTPXMock,
):
    client = AsyncSimpleFINClient("https://us%40er:p%3Ass@mock-simplefin/access")
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", json={})

    await client.get_info()

    request = httpx_mock.get_request()
    assert request is not None
    assert request.url.userinfo == b""
    credentials = base64.b64encode(b"us@er:p:ss").decode("ascii")
    assert request.headers["Authorization"] == f"Basic {credentials}"


@pytest.mark.parametrize("access_url", [None, ""])
async def test_requires_an_access_url(access_url: str | None):
    client = AsyncSimpleFINClient(access_url)

    with pytest.raises(ClientNotInitializedError, match="Client not initialized"):
        await client.get_info()
    with pytest.raises(ClientNotInitializedError):
        await client.get_accounts()
    with pytest.raises(ClientNotInitializedError):
        await client.get_account("Demo Savings")
    with pytest.raises(ClientNotInitializedError):
        await client.get_transactions()


async def test_uses_provided_http_client(httpx_mock: pytest_httpx.HTTPXMock):
    http_client = httpx.AsyncClient(base_url=ACCESS_URL)
    client = AsyncSimpleFINClient(http_client=http_client)
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", json={})

    await client.get_info()
    await client.aclose()

    assert client.client is http_client
    # The caller owns the provided client, so it stays open
    assert not http_client.is_closed
    await http_client.aclose()


async def test_async_context_manager_closes_an_owned_client():
    async with AsyncSimpleFINClient(ACCESS_URL) as client:
        assert not client.client.is_closed

    assert client.client.is_closed


# Retries


async def test_no_retries_by_default(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", status_code=503)

    with pytest.raises(httpx.HTTPStatusError):
        await AsyncSimpleFINClient(ACCESS_URL).get_info()

    assert len(httpx_mock.get_requests()) == 1
    assert sleeps == []


async def test_negative_retries_are_rejected():
    with pytest.raises(ValueError, match="retries"):
        AsyncSimpleFINClient(ACCESS_URL, retries=-1)


async def test_retries_then_succeeds(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", status_code=429)
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", status_code=503)
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/info", json={"versions": ["1.0"]}
    )
    client = AsyncSimpleFINClient(ACCESS_URL, retries=2)

    assert await client.get_info() == {"versions": ["1.0"]}

    # Exponential backoff, with the jitter fixed at one half
    assert sleeps == [0.25, 0.5]


async def test_gives_up_with_the_last_status_error(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    for _ in range(3):
        httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", status_code=503)
    client = AsyncSimpleFINClient(ACCESS_URL, retries=2)

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await client.get_info()

    assert exc_info.value.response.status_code == 503
    assert len(httpx_mock.get_requests()) == 3
    assert len(sleeps) == 2


async def test_other_statuses_are_not_retried(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", status_code=501)

    with pytest.raises(httpx.HTTPStatusError):
        await AsyncSimpleFINClient(ACCESS_URL, retries=3).get_info()

    assert len(httpx_mock.get_requests()) == 1
    assert sleeps == []


async def test_respects_retry_after(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/info",
        status_code=429,
        headers={"Retry-After": "7"},
    )
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", json={})

    await AsyncSimpleFINClient(ACCESS_URL, retries=1).get_info()

    assert sleeps == [7.0]


async def test_gives_up_on_a_long_retry_after(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/info",
        status_code=429,
        headers={"Retry-After": "3600"},
    )

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await AsyncSimpleFINClient(ACCESS_URL, retries=3).get_info()

    assert exc_info.value.response.status_code == 429
    assert len(httpx_mock.get_requests()) == 1
    assert sleeps == []


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.RemoteProtocolError("closed"),
    ],
)
async def test_retries_transport_errors(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps, error
):
    httpx_mock.add_exception(error)
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", json={})

    await AsyncSimpleFINClient(ACCESS_URL, retries=1).get_info()

    assert len(sleeps) == 1


async def test_raises_the_last_transport_error(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_exception(httpx.ConnectError("refused"))
    httpx_mock.add_exception(httpx.ConnectError("refused"))

    with pytest.raises(httpx.ConnectError):
        await AsyncSimpleFINClient(ACCESS_URL, retries=1).get_info()

    assert len(sleeps) == 1


async def test_other_transport_errors_are_not_retried(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_exception(httpx.UnsupportedProtocol("bad scheme"))

    with pytest.raises(httpx.UnsupportedProtocol):
        await AsyncSimpleFINClient(ACCESS_URL, retries=3).get_info()

    assert sleeps == []


async def test_retries_apply_to_a_provided_http_client(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", status_code=500)
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", json={})
    async with httpx.AsyncClient(base_url=ACCESS_URL) as http_client:
        client = AsyncSimpleFINClient(http_client=http_client, retries=1)

        await client.get_info()

    assert len(sleeps) == 1


async def test_retries_are_logged_without_credentials(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps, caplog: pytest.LogCaptureFixture
):
    httpx_mock.add_response(
        method="GET", url="https://mock-simplefin/access/info", status_code=503
    )
    httpx_mock.add_response(
        method="GET", url="https://mock-simplefin/access/info", json={}
    )
    client = AsyncSimpleFINClient(
        "https://user:secret@mock-simplefin/access", retries=1
    )

    with caplog.at_level(logging.WARNING, logger="simplefin.client"):
        await client.get_info()

    assert "GET /info failed (status 503); retry 1 of 1 in 0.2s" in caplog.text
    assert "secret" not in caplog.text
