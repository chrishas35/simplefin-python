import base64
import csv
import datetime as dt
import io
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


def test_transactions_none_found(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET",
        url=transactions_url("Demo Savings", 7),
        json={"errors": [], "accounts": []},
    )

    result = runner.invoke(cli, ["transactions", "Demo Savings"])

    assert result.exit_code == 0
    assert "No transactions found" in result.output


def test_info(runner: CliRunner, httpx_mock: pytest_httpx.HTTPXMock):
    httpx_mock.add_response(
        method="GET", url=f"{ACCESS_URL}/info", json=load_fixture("info")
    )

    result = runner.invoke(cli, ["info"])

    assert result.exit_code == 0
    assert "versions" in result.output
    assert "1.0" in result.output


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
    httpx_mock.add_response(url=f"{ACCESS_URL}/accounts?balances-only=1", json=data)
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
