import base64
import csv
import datetime as dt
import io
import json
from zoneinfo import ZoneInfo

import pytest
import pytest_httpx
from click.testing import CliRunner

from simplefin.cli import DateTimeEncoder, cli

ACCESS_URL = "https://mock-simplefin/access"
CENTRAL = ZoneInfo("America/Chicago")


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
    return f"{ACCESS_URL}/accounts?account={account_id}&start-date={start}&version=1"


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
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=1",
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
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=1",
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
        url=f"{ACCESS_URL}/accounts?start-date={start}&version=1",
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
        url=f"{ACCESS_URL}/accounts?start-date={start}&version=1",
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
        url=f"{ACCESS_URL}/accounts?account=Demo%20Savings&start-date={start}&end-date={end}&version=1",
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
        url=f"{ACCESS_URL}/accounts?account=Demo%20Savings&start-date={start}&end-date={end}&version=1",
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
        url=f"{ACCESS_URL}/accounts?balances-only=1&version=1", json=data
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
