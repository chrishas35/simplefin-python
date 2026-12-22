import base64
import datetime as dt
import logging

import httpx
import pytest
import pytest_httpx

from simplefin import SimpleFINClient
from simplefin._retry import MAX_DELAY, parse_retry_after, retry_delay

INFO_URL = "https://mock-simplefin/access/info"
ACCESS_URL = "https://user:secret@mock-simplefin/access"
NOW = dt.datetime(2026, 12, 22, 12, 0, tzinfo=dt.UTC)


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr("simplefin.client.time.sleep", recorded.append)
    monkeypatch.setattr("simplefin._retry.random.random", lambda: 0.5)
    return recorded


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("120", 120.0),
        (" 3 ", 3.0),
        ("Tue, 22 Dec 2026 12:00:30 GMT", 30.0),
        ("Tue, 22 Dec 2026 11:00:00 GMT", 0.0),
        ("Tue, 22 Dec 2026 12:00:30 -0000", 30.0),
        ("soon", None),
        ("-5", None),
        ("", None),
    ],
)
def test_parse_retry_after(value: str | None, expected: float | None):
    assert parse_retry_after(value, NOW) == expected


def test_retry_delay_backs_off_exponentially_with_jitter():
    assert retry_delay(0, rand=1.0) == 0.5
    assert retry_delay(1, rand=1.0) == 1.0
    assert retry_delay(2, rand=0.5) == 1.0
    delay = retry_delay(0)
    assert delay is not None
    assert 0 <= delay < 0.5


def test_retry_delay_is_capped():
    assert retry_delay(20, rand=1.0) == MAX_DELAY


def test_retry_delay_gives_up_on_a_long_retry_after():
    assert retry_delay(0, MAX_DELAY) == MAX_DELAY
    assert retry_delay(0, MAX_DELAY + 1) is None


def test_retry_delay_prefers_retry_after():
    assert retry_delay(3, 2.0) == 2.0


def test_no_retries_by_default(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_response(method="GET", url=INFO_URL, status_code=503)
    client = SimpleFINClient(ACCESS_URL)

    with pytest.raises(httpx.HTTPStatusError):
        client.get_info()

    assert len(httpx_mock.get_requests()) == 1
    assert sleeps == []


def test_negative_retries_are_rejected():
    with pytest.raises(ValueError, match="retries"):
        SimpleFINClient(ACCESS_URL, retries=-1)


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_retries_then_succeeds(httpx_mock: pytest_httpx.HTTPXMock, sleeps, status):
    httpx_mock.add_response(method="GET", url=INFO_URL, status_code=status)
    httpx_mock.add_response(method="GET", url=INFO_URL, status_code=status)
    httpx_mock.add_response(method="GET", url=INFO_URL, json={"versions": ["1.0"]})
    client = SimpleFINClient(ACCESS_URL, retries=2)

    assert client.get_info() == {"versions": ["1.0"]}

    # Exponential backoff, with the jitter fixed at one half
    assert sleeps == [0.25, 0.5]


def test_gives_up_with_the_last_status_error(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    for _ in range(3):
        httpx_mock.add_response(method="GET", url=INFO_URL, status_code=503)
    client = SimpleFINClient(ACCESS_URL, retries=2)

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        client.get_info()

    assert exc_info.value.response.status_code == 503
    assert len(httpx_mock.get_requests()) == 3
    assert len(sleeps) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 501])
def test_other_statuses_are_not_retried(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps, status
):
    httpx_mock.add_response(method="GET", url=INFO_URL, status_code=status)
    client = SimpleFINClient(ACCESS_URL, retries=3)

    with pytest.raises(httpx.HTTPStatusError):
        client.get_info()

    assert len(httpx_mock.get_requests()) == 1
    assert sleeps == []


def test_respects_retry_after_seconds(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_response(
        method="GET", url=INFO_URL, status_code=429, headers={"Retry-After": "7"}
    )
    httpx_mock.add_response(method="GET", url=INFO_URL, json={})
    client = SimpleFINClient(ACCESS_URL, retries=1)

    client.get_info()

    assert sleeps == [7.0]


def test_respects_retry_after_http_date(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    when = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=30)
    httpx_mock.add_response(
        method="GET",
        url=INFO_URL,
        status_code=503,
        headers={"Retry-After": when.strftime("%a, %d %b %Y %H:%M:%S GMT")},
    )
    httpx_mock.add_response(method="GET", url=INFO_URL, json={})
    client = SimpleFINClient(ACCESS_URL, retries=1)

    client.get_info()

    assert 25 < sleeps[0] <= 30


def test_gives_up_on_a_long_retry_after(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_response(
        method="GET", url=INFO_URL, status_code=429, headers={"Retry-After": "3600"}
    )
    client = SimpleFINClient(ACCESS_URL, retries=3)

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        client.get_info()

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
def test_retries_transport_errors(httpx_mock: pytest_httpx.HTTPXMock, sleeps, error):
    httpx_mock.add_exception(error)
    httpx_mock.add_response(method="GET", url=INFO_URL, json={})
    client = SimpleFINClient(ACCESS_URL, retries=1)

    client.get_info()

    assert len(sleeps) == 1


def test_raises_the_last_transport_error(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_exception(httpx.ConnectError("refused"))
    httpx_mock.add_exception(httpx.ConnectError("refused"))
    client = SimpleFINClient(ACCESS_URL, retries=1)

    with pytest.raises(httpx.ConnectError):
        client.get_info()

    assert len(sleeps) == 1


def test_other_transport_errors_are_not_retried(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_exception(httpx.UnsupportedProtocol("bad scheme"))
    client = SimpleFINClient(ACCESS_URL, retries=3)

    with pytest.raises(httpx.UnsupportedProtocol):
        client.get_info()

    assert sleeps == []


def test_retries_accounts_requests(httpx_mock: pytest_httpx.HTTPXMock, sleeps):
    httpx_mock.add_response(method="GET", status_code=502)
    httpx_mock.add_response(method="GET", json={"errors": [], "accounts": []})
    httpx_mock.add_response(method="GET", status_code=502)
    httpx_mock.add_response(method="GET", json={"errors": [], "accounts": []})
    client = SimpleFINClient(ACCESS_URL, retries=1)

    assert client.get_accounts() == []
    assert client.get_transactions().accounts == ()
    assert len(sleeps) == 2


def test_retries_apply_to_a_provided_http_client(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    httpx_mock.add_response(method="GET", url=INFO_URL, status_code=500)
    httpx_mock.add_response(method="GET", url=INFO_URL, json={})
    http_client = httpx.Client(base_url="https://mock-simplefin/access")
    client = SimpleFINClient(http_client=http_client, retries=1)

    client.get_info()

    assert len(sleeps) == 1


def test_claiming_a_setup_token_is_never_retried(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps
):
    claim_url = "https://mock-simplefin/claim"
    token = base64.b64encode(claim_url.encode()).decode()
    httpx_mock.add_response(method="POST", url=claim_url, status_code=503)

    with pytest.raises(httpx.HTTPStatusError):
        SimpleFINClient.get_access_url(token)

    assert len(httpx_mock.get_requests()) == 1
    assert sleeps == []


def test_retries_are_logged_without_credentials(
    httpx_mock: pytest_httpx.HTTPXMock, sleeps, caplog: pytest.LogCaptureFixture
):
    httpx_mock.add_response(method="GET", url=INFO_URL, status_code=503)
    httpx_mock.add_response(method="GET", url=INFO_URL, json={})
    client = SimpleFINClient(ACCESS_URL, retries=1)

    with caplog.at_level(logging.WARNING, logger="simplefin.client"):
        client.get_info()

    assert "GET /info failed (status 503); retry 1 of 1 in 0.2s" in caplog.text
    assert "secret" not in caplog.text
