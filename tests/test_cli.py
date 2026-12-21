import base64
import datetime as dt
import json

import pytest
import pytest_httpx
from click.testing import CliRunner

from simplefin.cli import DateTimeEncoder, cli

ACCESS_URL = "https://mock-simplefin/access"


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.setenv("SIMPLEFIN_ACCESS_URL", ACCESS_URL)
    # Wide enough that rich doesn't wrap or truncate tables and JSON
    monkeypatch.setenv("COLUMNS", "200")
    return CliRunner()


def load_fixture(name: str) -> dict:
    with open(f"tests/fixtures/{name}.json") as f:
        return json.load(f)


def transactions_url(account_id: str, lookback_days: int) -> str:
    start_date = dt.date.today() - dt.timedelta(days=lookback_days)
    start = int(dt.datetime.combine(start_date, dt.time.min).timestamp())
    return f"{ACCESS_URL}/accounts?account={account_id}&start-date={start}"


def test_setup(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    claim_url = "https://mock-simplefin/claim"
    setup_token = base64.b64encode(claim_url.encode("utf-8")).decode("utf-8")
    httpx_mock.add_response(method="POST", url=claim_url, text=ACCESS_URL)

    result = runner.invoke(cli, ["setup"], input=f"{setup_token}\n")

    assert result.exit_code == 0
    assert f"Access URL: {ACCESS_URL}" in result.output


def test_accounts_table(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?balances-only=1",
        json=load_fixture("accounts"),
    )

    result = runner.invoke(cli, ["accounts"])

    assert result.exit_code == 0
    assert "SimpleFIN Savings" in result.output
    assert "114125.50" in result.output
    assert "Demo Checking" in result.output


def test_accounts_json(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    accounts_response = load_fixture("accounts")
    httpx_mock.add_response(
        method="GET",
        url=f"{ACCESS_URL}/accounts?balances-only=1",
        json=accounts_response,
    )

    result = runner.invoke(cli, ["accounts", "--format", "json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == accounts_response["accounts"]


def test_transactions_table(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Savings", 7),
        json=load_fixture("transactions"),
    )

    result = runner.invoke(cli, ["transactions", "Demo Savings"])

    assert result.exit_code == 0
    assert "John's Fishin Shack" in result.output
    assert "-50.00" in result.output
    # posted 1736496000 is 2025-01-10 08:00 UTC
    assert "10 Jan 2025" in result.output


def test_transactions_json(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    transactions_response = load_fixture("transactions")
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
