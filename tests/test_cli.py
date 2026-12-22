import base64
import csv
import datetime as dt
import io
import json
from collections.abc import Iterator
from zoneinfo import ZoneInfo

import httpx
import keyring
import pytest
import pytest_httpx
from click.testing import CliRunner
from keyring.backend import KeyringBackend
from keyring.errors import NoKeyringError, PasswordDeleteError

from simplefin.cli import KEYRING_SERVICE, KEYRING_USERNAME, DateTimeEncoder, cli
from simplefin.client import SimpleFINClient, SimpleFINError

ACCESS_URL = "https://mock-simplefin/access"
CENTRAL = ZoneInfo("America/Chicago")


class MemoryKeyring(KeyringBackend):
    def __init__(self) -> None:
        super().__init__()
        self.passwords: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.passwords.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.passwords[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        try:
            del self.passwords[(service, username)]
        except KeyError:
            raise PasswordDeleteError("not found") from None


class LockedError(Exception):
    """Like secretstorage's LockedException, which keyring doesn't wrap."""


class FailingKeyring(KeyringBackend):
    """Raises error from every call, like a missing or locked keychain."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def get_password(self, service: str, username: str) -> str | None:
        raise self.error

    def set_password(self, service: str, username: str, password: str) -> None:
        raise self.error

    def delete_password(self, service: str, username: str) -> None:
        raise self.error


class DenyingKeyring(MemoryKeyring):
    """Refuses deletion with PasswordDeleteError, as macOS does."""

    def delete_password(self, service: str, username: str) -> None:
        raise PasswordDeleteError("denied")


class LockedDenyingKeyring(DenyingKeyring):
    """Refuses deletion and can't be read either."""

    def get_password(self, service: str, username: str) -> str | None:
        raise LockedError("locked")


@pytest.fixture(autouse=True)
def memory_keyring() -> Iterator[MemoryKeyring]:
    """Keep tests away from the real keychain."""
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


@pytest.fixture(
    params=[NoKeyringError("no backend"), LockedError("locked")],
    ids=["no-keyring", "locked"],
)
def failing_keyring(request: pytest.FixtureRequest) -> None:
    # memory_keyring restores the original backend afterwards
    keyring.set_keyring(FailingKeyring(request.param))


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.setenv("SIMPLEFIN_ACCESS_URL", ACCESS_URL)
    # Wide enough that rich doesn't wrap or truncate tables and JSON
    monkeypatch.setenv("COLUMNS", "200")
    return CliRunner()


def load_fixture(name: str) -> dict:
    with open(f"tests/fixtures/{name}.json") as f:
        return json.load(f)


def transactions_url(
    account_id: str, lookback_days: int, tz: dt.tzinfo | None = None
) -> str:
    start_date = dt.datetime.now(tz).date() - dt.timedelta(days=lookback_days)
    start = int(dt.datetime.combine(start_date, dt.time.min, tzinfo=tz).timestamp())
    return f"{ACCESS_URL}/accounts?account={account_id}&start-date={start}&version=2"


def mock_claim(httpx_mock: pytest_httpx.HTTPXMock) -> str:
    """Mock claiming the access URL, and return the setup token that claims it."""
    claim_url = "https://mock-simplefin/claim"
    httpx_mock.add_response(method="POST", url=claim_url, text=ACCESS_URL)
    return base64.b64encode(claim_url.encode("utf-8")).decode("utf-8")


def test_setup_stores_access_url(
    runner: CliRunner,
    httpx_mock: pytest_httpx.HTTPXMock,
    memory_keyring: MemoryKeyring,
):
    setup_token = mock_claim(httpx_mock)

    result = runner.invoke(cli, ["setup"], input=f"{setup_token}\n")

    assert result.exit_code == 0
    assert "Access URL stored in the keychain." in result.output
    assert ACCESS_URL not in result.output
    assert memory_keyring.passwords == {(KEYRING_SERVICE, KEYRING_USERNAME): ACCESS_URL}


def test_setup_print(
    runner: CliRunner,
    httpx_mock: pytest_httpx.HTTPXMock,
    memory_keyring: MemoryKeyring,
):
    setup_token = mock_claim(httpx_mock)

    result = runner.invoke(cli, ["setup", "--print"], input=f"{setup_token}\n")

    assert result.exit_code == 0
    assert f"Access URL: {ACCESS_URL}" in result.output
    assert memory_keyring.passwords == {}


@pytest.mark.usefixtures("failing_keyring")
def test_setup_prints_when_keychain_unavailable(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock
):
    setup_token = mock_claim(httpx_mock)

    result = runner.invoke(cli, ["setup"], input=f"{setup_token}\n")

    assert result.exit_code == 0
    assert "Could not store the access URL in the keychain" in result.output
    assert f"Access URL: {ACCESS_URL}" in result.output


def test_logout(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, memory_keyring: MemoryKeyring
):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")
    memory_keyring.passwords[(KEYRING_SERVICE, KEYRING_USERNAME)] = ACCESS_URL

    result = runner.invoke(cli, ["logout"])

    assert result.exit_code == 0
    assert result.output == "Access URL removed from the keychain.\n"
    assert memory_keyring.passwords == {}


def test_logout_when_nothing_stored(runner: CliRunner, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")

    result = runner.invoke(cli, ["logout"])

    assert result.exit_code == 0
    assert result.output == "No access URL is stored in the keychain.\n"


def test_logout_notes_env_var(runner: CliRunner):
    result = runner.invoke(cli, ["logout"])

    assert result.exit_code == 0
    assert "SIMPLEFIN_ACCESS_URL is still set and will be used." in result.output


@pytest.mark.usefixtures("failing_keyring")
def test_logout_when_keychain_unavailable(runner: CliRunner):
    result = runner.invoke(cli, ["logout"])

    assert result.exit_code == 1
    assert "Could not remove the access URL from the keychain" in result.output


def test_logout_when_deletion_refused(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")
    backend = DenyingKeyring()
    backend.passwords[(KEYRING_SERVICE, KEYRING_USERNAME)] = ACCESS_URL
    keyring.set_keyring(backend)

    result = runner.invoke(cli, ["logout"])

    assert result.exit_code == 1
    assert "Could not remove the access URL from the keychain" in result.output


def test_logout_when_deletion_refused_and_nothing_stored(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")
    keyring.set_keyring(DenyingKeyring())

    result = runner.invoke(cli, ["logout"])

    assert result.exit_code == 0
    assert result.output == "No access URL is stored in the keychain.\n"


def test_logout_when_deletion_refused_and_keychain_unreadable(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")
    keyring.set_keyring(LockedDenyingKeyring())

    result = runner.invoke(cli, ["logout"])

    assert result.exit_code == 1
    assert "Could not remove the access URL from the keychain" in result.output


def test_access_url_from_keychain(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    httpx_mock: pytest_httpx.HTTPXMock,
    memory_keyring: MemoryKeyring,
):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")
    keychain_url = "https://mock-simplefin/keychain"
    memory_keyring.passwords[(KEYRING_SERVICE, KEYRING_USERNAME)] = keychain_url
    httpx_mock.add_response(
        method="GET", url=f"{keychain_url}/info", json=load_fixture("info")
    )

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 0


def test_env_var_takes_precedence_over_keychain(
    runner: CliRunner,
    httpx_mock: pytest_httpx.HTTPXMock,
    memory_keyring: MemoryKeyring,
):
    memory_keyring.passwords[(KEYRING_SERVICE, KEYRING_USERNAME)] = (
        "https://mock-simplefin/keychain"
    )
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/info", json=load_fixture("info")
    )

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 0


@pytest.mark.usefixtures("failing_keyring")
def test_access_url_when_keychain_unavailable(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 1
    assert "Could not read the access URL from the keychain" in result.stderr
    assert "No access URL found" in result.stderr


@pytest.mark.parametrize("command", ["accounts", "transactions", "info"])
def test_access_url_missing(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, command: str
):
    monkeypatch.delenv("SIMPLEFIN_ACCESS_URL")

    result = runner.invoke(cli, [command])

    assert result.exit_code == 1
    assert result.stderr == (
        "Error: No access URL found. "
        "Run `simplefin setup`, or set SIMPLEFIN_ACCESS_URL.\n"
    )


def test_setup_token_rejected(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    claim_url = "https://mock-simplefin/claim"
    httpx_mock.add_response(method="POST", url=claim_url, status_code=403)
    setup_token = base64.b64encode(claim_url.encode("utf-8")).decode("utf-8")

    result = runner.invoke(cli, ["setup"], input=f"{setup_token}\n")

    assert result.exit_code == 3
    assert result.stderr == (
        "Error: The setup token was rejected. Setup tokens can only be used "
        "once, so create a new one in SimpleFIN Bridge.\n"
    )


@pytest.mark.parametrize(
    "setup_token",
    [
        "not a token",
        base64.b64encode(b"\xff").decode("utf-8"),
        base64.b64encode(b"not a url").decode("utf-8"),
        base64.b64encode(b"https://example.com:abc").decode("utf-8"),
    ],
    ids=["not-base64", "not-utf8", "not-a-url", "invalid-url"],
)
def test_setup_token_invalid(runner: CliRunner, setup_token: str):
    result = runner.invoke(cli, ["setup"], input=f"{setup_token}\n")

    assert result.exit_code == 3
    assert result.stderr == (
        "Error: The setup token is not valid. Copy it again from SimpleFIN Bridge.\n"
    )


@pytest.mark.parametrize("status_code", [401, 403])
def test_access_denied(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, status_code: int
):
    httpx_mock.add_response(url=f"{ACCESS_URL}/info", status_code=status_code)

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 3
    assert result.stderr == (
        "Error: The SimpleFIN server denied access, so the access URL may have "
        "been revoked. Run `simplefin setup` with a new setup token.\n"
    )


def test_http_error(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(url=f"{ACCESS_URL}/info", status_code=500)

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 5
    assert result.stderr == (
        "Error: The SimpleFIN server returned HTTP 500 Internal Server Error.\n"
    )


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (httpx.ConnectError("connection refused"), "connection refused"),
        (httpx.ReadTimeout(""), "ReadTimeout"),
    ],
    ids=["connect", "timeout"],
)
def test_network_error(
    runner: CliRunner,
    httpx_mock: pytest_httpx.HTTPXMock,
    error: httpx.TransportError,
    message: str,
):
    httpx_mock.add_exception(error, url=f"{ACCESS_URL}/info")

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 4
    assert result.stderr == f"Error: Could not reach the SimpleFIN server: {message}\n"


@pytest.mark.parametrize(
    "response",
    [
        {"text": "<html>Not JSON</html>"},
        {"content": b"\x00", "headers": {"Content-Encoding": "gzip"}},
    ],
    ids=["not-json", "undecodable"],
)
def test_invalid_response(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, response: dict
):
    httpx_mock.add_response(url=f"{ACCESS_URL}/info", **response)

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 5
    assert result.stderr == (
        "Error: The SimpleFIN server returned an invalid response.\n"
    )


def test_unexpected_response(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    response = load_fixture("accounts")
    del response["accounts"][0]["id"]
    httpx_mock.add_response(
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2", json=response
    )

    result = runner.invoke(cli, ["accounts"])

    assert result.exit_code == 5
    assert result.stderr == (
        "Error: The SimpleFIN server returned an unexpected response.\n"
    )


@pytest.mark.parametrize("format", ["table", "csv"])
def test_accounts_with_missing_fields(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, format: str
):
    httpx_mock.add_response(
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2",
        json={"errors": [], "accounts": [{"id": "Demo Savings"}]},
    )

    result = runner.invoke(cli, ["accounts", "--format", format])

    assert result.exit_code == 0
    assert "Demo Savings" in result.stdout
    assert "None" not in result.stdout


@pytest.mark.parametrize("access_url", ["not a url", "https://example.com:abc"])
def test_access_url_invalid(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, access_url: str
):
    monkeypatch.setenv("SIMPLEFIN_ACCESS_URL", access_url)

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 1
    assert result.stderr == (
        "Error: The access URL is invalid. "
        "Run `simplefin setup`, or set SIMPLEFIN_ACCESS_URL.\n"
    )


def test_client_error(runner: CliRunner, monkeypatch: pytest.MonkeyPatch):
    def get_info(self: SimpleFINClient) -> dict:
        raise SimpleFINError("Something went wrong")

    monkeypatch.setattr(SimpleFINClient, "get_info", get_info)

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 1
    assert result.stderr == "Error: Something went wrong\n"


def test_accounts_table(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2",
        json=load_fixture("accounts"),
    )

    result = runner.invoke(cli, ["accounts"])

    assert result.exit_code == 0
    assert "SimpleFIN Savings" in result.output
    assert "114125.50" in result.output
    assert "Demo Checking" in result.output


def test_accounts_json(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    accounts_response = load_fixture("accounts")
    accounts_response["accounts"][0]["name"] = "[red]" + "x" * 240
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2",
        json=accounts_response,
    )

    result = runner.invoke(cli, ["accounts", "--format", "json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == accounts_response["accounts"]


def test_transactions_table(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Savings", 7, CENTRAL),
        json=load_fixture("transactions"),
    )

    result = runner.invoke(
        cli, ["transactions", "Demo Savings", "--timezone", "America/Chicago"]
    )

    assert result.exit_code == 0
    assert "John's Fishin Shack" in result.output
    assert "-50.00" in result.output
    # posted 1736496000 is 2025-01-10 08:00 UTC, 02:00 US Central
    assert "10 Jan 2025" in result.output


def test_transactions_json(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    transactions_response = load_fixture("transactions")
    transactions_response["accounts"][0]["transactions"][0]["memo"] = (
        "[red]" + "x" * 240
    )
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Savings", 30),
        json=transactions_response,
    )

    result = runner.invoke(
        cli,
        ["transactions", "Demo Savings", "--format", "json", "--lookback-days", "30"],
    )

    assert result.exit_code == 0
    assert json.loads(result.output) == transactions_response


@pytest.mark.parametrize("format", ["table", "json"])
def test_transactions_pending(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, format: str
):
    response = {
        "errors": [],
        "accounts": [
            {
                "id": "Demo Savings",
                "name": "SimpleFIN Savings",
                "transactions": [
                    {"posted": 0, "payee": "Coffee shop", "amount": "-5.00"},
                    {
                        "posted": 1736496000,
                        "payee": "Book shop",
                        "amount": "-20.00",
                        "pending": True,
                    },
                ],
            }
        ],
    }
    httpx_mock.add_response(
        method="GET",
        url=f"{transactions_url('Demo Savings', 7)}&pending=1",
        json=response,
    )

    result = runner.invoke(
        cli, ["transactions", "Demo Savings", "--pending", "--format", format]
    )

    assert result.exit_code == 0
    if format == "json":
        assert json.loads(result.stdout) == response
    else:
        assert result.stdout.count("Pending") == 2
        assert "1970" not in result.stdout
        assert "Coffee shop" in result.stdout
        assert "Book shop" in result.stdout


@pytest.mark.parametrize("format", ["table", "json"])
def test_transactions_for_all_accounts(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, format: str
):
    start_date = dt.date.today() - dt.timedelta(days=7)
    start = int(dt.datetime.combine(start_date, dt.time.min).timestamp())
    response = {
        "errors": [],
        "accounts": [
            {
                "id": account_id,
                "name": f"SimpleFIN {account_id}",
                "transactions": [
                    {"posted": 1736496000, "payee": payee, "amount": "-5.00"}
                ],
            }
            for account_id, payee in [("Savings", "Bakery"), ("Checking", "Grocer")]
        ],
    }
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?start-date={start}&version=2",
        json=response,
    )

    result = runner.invoke(cli, ["transactions", "--format", format])

    assert result.exit_code == 0
    assert len(httpx_mock.get_requests()) == 1
    if format == "json":
        assert json.loads(result.stdout) == response
    else:
        assert "Transactions for SimpleFIN Savings" in result.stdout
        assert "Account ID: Savings" in result.stdout
        assert "Transactions for SimpleFIN Checking" in result.stdout
        assert "Account ID: Checking" in result.stdout
        assert "Bakery" in result.stdout
        assert "Grocer" in result.stdout


def test_transactions_skips_accounts_without_transactions(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock
):
    start_date = dt.date.today() - dt.timedelta(days=7)
    start = int(dt.datetime.combine(start_date, dt.time.min).timestamp())
    response = {
        "errors": [],
        "accounts": [
            {
                "id": "Savings",
                "name": "SimpleFIN Savings",
                "transactions": [
                    {"posted": 1736496000, "payee": "Bakery", "amount": "-5.00"}
                ],
            },
            {"id": "Empty", "name": "Empty", "transactions": []},
            {"id": "Omitted", "name": "Omitted"},
        ],
    }
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?start-date={start}&version=2",
        json=response,
    )

    result = runner.invoke(cli, ["transactions"])

    assert result.exit_code == 0
    assert "Transactions for SimpleFIN Savings" in result.stdout
    assert "Empty" not in result.stdout
    assert "Omitted" not in result.stdout


@pytest.mark.parametrize("transactions", [[], None])
def test_transactions_none_found_for_account(
    runner: CliRunner,
    httpx_mock: pytest_httpx.HTTPXMock,
    transactions: list | None,
):
    account: dict = {"id": "Demo Empty Account"}
    if transactions is not None:
        account["transactions"] = transactions
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Empty Account", 7),
        json={"errors": [], "accounts": [account]},
    )

    result = runner.invoke(cli, ["transactions", "Demo Empty Account"])

    assert result.exit_code == 0
    assert "No transactions found" in result.output


def test_transactions_title_does_not_wrap(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock
):
    account_id = "ACT-3f9c2b1e-8d4a-4c6f-9b2e-1a7d5e0c4f88"
    httpx_mock.add_response(
        method="GET",
        url=transactions_url(account_id, 7),
        json={
            "errors": [],
            "accounts": [
                {
                    "id": account_id,
                    "name": "A Long Account Name For Wrapping",
                    "transactions": [
                        {"posted": 1736496000, "payee": "Cafe", "amount": "-5.00"}
                    ],
                }
            ],
        },
    )

    result = runner.invoke(cli, ["transactions", account_id])

    assert result.exit_code == 0
    assert "Transactions for A Long Account Name For Wrapping" in result.stdout
    assert f"Account ID: {account_id}" in result.stdout


def test_transactions_date_range(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    start = 1735711200  # 2025-01-01 midnight US Central
    end = 1736575200  # 2025-01-11 midnight US Central, the day after --end-date
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?account=Demo%20Savings&start-date={start}&end-date={end}&version=2",
        json={"errors": [], "accounts": []},
    )

    result = runner.invoke(
        cli,
        [
            "transactions",
            "Demo Savings",
            "--start-date",
            "2025-01-01",
            "--end-date",
            "2025-01-10",
            "--timezone",
            "America/Chicago",
        ],
    )

    assert result.exit_code == 0
    assert "No transactions found" in result.output


@pytest.mark.parametrize(
    "lookback_args, start",
    [
        # Midnight US Central
        ([], 1735884000),  # 2025-01-03, the default 7 days back
        (["--lookback-days", "30"], 1733896800),  # 2024-12-11
        (["--lookback-days", "0"], 1736488800),  # 2025-01-10
    ],
)
def test_transactions_lookback_counts_from_end_date(
    runner: CliRunner,
    httpx_mock: pytest_httpx.HTTPXMock,
    lookback_args: list[str],
    start: int,
):
    end = 1736575200  # 2025-01-11 midnight US Central, the day after --end-date
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?account=Demo%20Savings&start-date={start}&end-date={end}&version=2",
        json={"errors": [], "accounts": []},
    )

    result = runner.invoke(
        cli,
        [
            "transactions",
            "Demo Savings",
            "--end-date",
            "2025-01-10",
            "--timezone",
            "America/Chicago",
            *lookback_args,
        ],
    )

    assert result.exit_code == 0


@pytest.mark.parametrize(
    "args, message",
    [
        (
            ["--start-date", "2025-01-01", "--lookback-days", "7"],
            "Use --start-date or --lookback-days, not both",
        ),
        (
            ["--start-date", "2025-01-10", "--end-date", "2025-01-09"],
            "--end-date must not be before the start date",
        ),
        (["--lookback-days", "-1"], "-1 is not in the range x>=0"),
        (["--timezone", "Mars/Olympus_Mons"], "unknown time zone 'Mars/Olympus_Mons'"),
    ],
)
def test_transactions_rejects_invalid_dates(
    runner: CliRunner, args: list[str], message: str
):
    result = runner.invoke(cli, ["transactions", *args])

    assert result.exit_code == 2
    assert message in result.output


def test_transactions_show_transacted_date(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock
):
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Savings", 7, CENTRAL),
        json={
            "errors": [],
            "accounts": [
                {
                    "id": "Demo Savings",
                    "name": "SimpleFIN Savings",
                    "transactions": [
                        {
                            "posted": 1765887997,  # 2025-12-16T12:26:37Z
                            "transacted_at": 1765719480,  # 2025-12-14T13:38:00Z
                            "payee": "Bakery",
                            "amount": "-5.00",
                        },
                        {
                            "posted": 1765887998,  # 2025-12-16T12:26:38Z
                            "payee": "Grocer",
                            "amount": "-20.00",
                        },
                    ],
                }
            ],
        },
    )

    result = runner.invoke(
        cli, ["transactions", "Demo Savings", "--timezone", "America/Chicago"]
    )

    assert result.exit_code == 0
    bakery = next(line for line in result.stdout.splitlines() if "Bakery" in line)
    grocer = next(line for line in result.stdout.splitlines() if "Grocer" in line)
    assert "14 Dec 2025" in bakery
    assert "16 Dec 2025" in grocer


@pytest.mark.parametrize(
    "zone, shown", [("America/Chicago", "14 Dec 2025"), ("Asia/Tokyo", "15 Dec 2025")]
)
def test_transactions_show_local_dates(
    runner: CliRunner,
    httpx_mock: pytest_httpx.HTTPXMock,
    zone: str,
    shown: str,
):
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Savings", 7, ZoneInfo(zone)),
        json={
            "errors": [],
            "accounts": [
                {
                    "id": "Demo Savings",
                    "name": "SimpleFIN Savings",
                    "transactions": [
                        {
                            "posted": 1765767600,  # 2025-12-15T03:00:00Z
                            "payee": "Bakery",
                            "amount": "-5.00",
                        }
                    ],
                }
            ],
        },
    )

    result = runner.invoke(cli, ["transactions", "Demo Savings", "--timezone", zone])

    assert result.exit_code == 0
    assert shown in result.stdout


def test_transactions_none_found(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Savings", 7),
        json={"errors": [], "accounts": []},
    )

    result = runner.invoke(cli, ["transactions", "Demo Savings"])

    assert result.exit_code == 0
    assert "No transactions found" in result.output


@pytest.mark.parametrize("args", [[], ["--format", "table"]])
def test_info(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, args: list[str]):
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/info", json=load_fixture("info")
    )

    result = runner.invoke(cli, ["info", *args])

    assert result.exit_code == 0
    assert "SimpleFIN Info" in result.output
    assert "versions" in result.output
    assert "1.0" in result.output


def test_info_table_lists_each_field(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock
):
    response = {"versions": ["1.0", "2.0"], "message": "Scheduled maintenance"}
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", json=response)

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 0
    assert "1.0, 2.0" in result.output
    assert "Scheduled maintenance" in result.output


def test_info_json(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    response = {**load_fixture("info"), "message": "[bold] " + "x" * 240}
    httpx_mock.add_response(method="GET", url=f"{ACCESS_URL}/info", json=response)

    result = runner.invoke(cli, ["info", "--format", "json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout) == response


def test_datetime_encoder():
    value = dt.datetime(2025, 1, 10, 8, 0, tzinfo=dt.UTC)

    assert json.dumps({"posted": value}, cls=DateTimeEncoder) == (
        '{"posted": "2025-01-10T08:00:00+00:00"}'
    )


def test_datetime_encoder_rejects_unknown_types():
    with pytest.raises(TypeError):
        json.dumps({"value": object()}, cls=DateTimeEncoder)


def test_accounts_csv(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    data = load_fixture("accounts")
    data["accounts"][0]["name"] = 'Savings, "joint"'
    httpx_mock.add_response(
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2", json=data
    )
    result = runner.invoke(cli, ["accounts", "--format", "csv"])
    assert result.exit_code == 0
    rows = list(csv.DictReader(io.StringIO(result.output)))
    assert len(rows) == len(data["accounts"])
    assert rows[0] == {
        "account_id": "Demo Savings",
        "institution": "SimpleFIN Demo",
        "name": 'Savings, "joint"',
        "currency": "USD",
        "balance": "114125.50",
    }


def test_accounts_csv_version_1(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    # Servers without version 2 send each account's institution in org
    account = {"id": "ACT-1", "org": {"name": "Example Bank"}}
    httpx_mock.add_response(
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2",
        json={"errors": [], "accounts": [account]},
    )

    result = runner.invoke(cli, ["accounts", "--format", "csv"])

    assert result.exit_code == 0
    rows = list(csv.DictReader(io.StringIO(result.output)))
    assert rows[0]["institution"] == "Example Bank"


def test_transactions_csv(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    data = load_fixture("transactions")
    txns = data["accounts"][0]["transactions"]
    txns[0]["description"] = "Bait, hooks\nand line"
    txns[1].pop("payee", None)
    txns[1]["posted"] = 0
    httpx_mock.add_response(url=transactions_url("Demo Savings", 7), json=data)
    result = runner.invoke(cli, ["transactions", "Demo Savings", "--format", "csv"])
    assert result.exit_code == 0
    rows = list(csv.DictReader(io.StringIO(result.output)))
    assert len(rows) == len(txns)
    assert rows[0]["description"] == txns[0]["description"]
    assert rows[0]["amount"] == "-50.00"
    assert rows[0]["posted"] == "2025-01-10"
    assert rows[1]["payee"] == rows[1]["posted"] == ""


def test_transactions_csv_empty(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        url=transactions_url("Demo Savings", 7), json={"accounts": []}
    )
    result = runner.invoke(cli, ["transactions", "Demo Savings", "--format", "csv"])
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        "account_id,transaction_id,posted,payee,description,amount,currency"
    ]


def test_transactions_without_payee(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock
):
    response = load_fixture("transactions")
    transaction = response["accounts"][0]["transactions"][0]
    del transaction["payee"]
    httpx_mock.add_response(
        method="GET", url=transactions_url("Demo Savings", 7), json=response
    )

    result = runner.invoke(cli, ["transactions", "Demo Savings"])

    assert result.exit_code == 0
    assert transaction["description"] in result.output


SERVER_ERRORS = [
    {
        "code": "con.auth",
        "msg": "Authentication failed for Example Bank",
        "conn_id": "CON-EXAMPLE",
    }
]


@pytest.mark.parametrize("format", ["table", "json", "csv"])
def test_accounts_prints_server_errors_to_stderr(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, format: str
):
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2",
        json={**load_fixture("accounts"), "errlist": SERVER_ERRORS},
    )

    result = runner.invoke(cli, ["accounts", "--format", format])

    assert result.exit_code == 0
    assert result.stderr == f"Warning: {SERVER_ERRORS[0]['msg']}\n"
    assert SERVER_ERRORS[0]["msg"] not in result.stdout
    if format == "json":
        json.loads(result.stdout)


@pytest.mark.parametrize("format", ["table", "json", "csv"])
def test_transactions_prints_server_errors_to_stderr(
    runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock, format: str
):
    # No accounts, so the table format takes its "No transactions found" path
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo%20Savings", 7),
        json={"errlist": SERVER_ERRORS, "accounts": []},
    )

    result = runner.invoke(cli, ["transactions", "Demo Savings", "--format", format])

    assert result.exit_code == 0
    assert result.stderr == f"Warning: {SERVER_ERRORS[0]['msg']}\n"
    if format == "json":
        assert json.loads(result.stdout)["errlist"] == SERVER_ERRORS
    else:
        assert SERVER_ERRORS[0]["msg"] not in result.stdout


def test_prints_version_1_errors(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    message = "Connection to Example Bank may need attention"
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=2",
        json={"errors": [message], "accounts": []},
    )

    result = runner.invoke(cli, ["accounts"])

    assert result.exit_code == 0
    assert result.stderr == f"Warning: {message}\n"
