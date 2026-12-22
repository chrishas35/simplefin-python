# SimpleFIN Python Library

## Installation

`pip install simplefin`

## Command line interface

### Setup

You will first need to get a setup token and convert it to an access URL.

1. Create a new application connection in you SimpleFIN Bridge account.
2. Copy the provided setup key to your clipboard.
3. Run `simplefin setup` and paste the setup key from above.

`simplefin setup` stores the Access URL in your system keychain (macOS
Keychain, Windows Credential Locker, or a Secret Service such as GNOME Keyring
on Linux). If no keychain is available, or you pass `--print`, it prints the
Access URL instead. Store it securely, as setup tokens can only be used once.

Run `simplefin logout` to remove the stored Access URL.

### Usage

Commands use the Access URL in the `SIMPLEFIN_ACCESS_URL` environment variable
when it's set, and the one in your keychain otherwise.

Use `simplefin accounts --format csv > accounts.csv` or
`simplefin transactions ACCOUNT_ID --format csv > transactions.csv` for a header
and one row per record. Posted dates (YYYY-MM-DD) use your system's time zone,
or the one given with `--timezone`. Unposted dates are blank. Import
identifiers and descriptions as text in spreadsheets to avoid interpreting their
contents as numbers or formulas.

When SimpleFIN reports a problem, such as a connection that needs
re-authenticating, `accounts` and `transactions` print it to stderr as a
warning after their output, since that account's data may be missing or out of
date. Standard output stays clean for JSON and CSV. In Python, the client logs
each problem as a warning and keeps the latest ones in `SimpleFINClient.errors`.

Examples below leverage the SimpleFIN Bridge Demo Access URL of `https://demo:demo@beta-bridge.simplefin.org/simplefin`. Real world Account IDs will be in the format of `ACT-[guid]`.

#### Get accounts

`simplefin accounts [--format FORMAT]`

<!-- [[[cog
import cog
from simplefin import cli
from click.testing import CliRunner
runner = CliRunner()
result = runner.invoke(cli, ["accounts"])
cog.out(
    "```\n❯ simplefin accounts\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin accounts
                             SimpleFIN Accounts                              
┏━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━┓
┃ Institution    ┃ Account                 ┃ Balance   ┃ Account ID         ┃
┡━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━┩
│ SimpleFIN Demo │ SimpleFIN Savings       │ 114685.51 │ Demo Savings       │
│ SimpleFIN Demo │ SimpleFIN Checking      │ 25035.51  │ Demo Checking      │
│ SimpleFIN Demo │ SimpleFIN Empty Account │ 0.00      │ Demo Empty Account │
└────────────────┴─────────────────────────┴───────────┴────────────────────┘
```
<!-- [[[end]]] -->

##### JSON output

<!-- [[[cog
import cog
from simplefin import cli
from click.testing import CliRunner
runner = CliRunner()
result = runner.invoke(cli, ["accounts", "--format", "json"])
cog.out(
    "```\n❯ simplefin accounts --format json\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin accounts --format json
[
    {
        "id": "Demo Savings",
        "name": "SimpleFIN Savings",
        "currency": "USD",
        "balance": "114685.51",
        "available-balance": "114685.51",
        "balance-date": 1797811200,
        "transactions": [],
        "holdings": [],
        "org": {
            "domain": "beta-bridge.simplefin.org",
            "name": "SimpleFIN Demo",
            "sfin-url": "https://beta-bridge.simplefin.org/simplefin",
            "url": "https://beta-bridge.simplefin.org",
            "id": "simplefin.demoorg"
        }
    },
    {
        "id": "Demo Checking",
        "name": "SimpleFIN Checking",
        "currency": "USD",
        "balance": "25035.51",
        "available-balance": "25035.51",
        "balance-date": 1797811200,
        "transactions": [],
        "holdings": [],
        "org": {
            "domain": "beta-bridge.simplefin.org",
            "name": "SimpleFIN Demo",
            "sfin-url": "https://beta-bridge.simplefin.org/simplefin",
            "url": "https://beta-bridge.simplefin.org",
            "id": "simplefin.demoorg"
        }
    },
    {
        "id": "Demo Empty Account",
        "name": "SimpleFIN Empty Account",
        "currency": "USD",
        "balance": "0.00",
        "available-balance": "0.00",
        "balance-date": 1797811200,
        "transactions": [],
        "holdings": [],
        "org": {
            "domain": "beta-bridge.simplefin.org",
            "name": "SimpleFIN Demo",
            "sfin-url": "https://beta-bridge.simplefin.org/simplefin",
            "url": "https://beta-bridge.simplefin.org",
            "id": "simplefin.demoorg"
        }
    }
]
```
<!-- [[[end]]] -->

#### Get transactions

`simplefin transactions [ACCOUNT_ID] [--format FORMAT] [--lookback-days INTEGER | --start-date YYYY-MM-DD] [--end-date YYYY-MM-DD] [--timezone NAME] [--pending]`

Pass an account ID for one account, or omit it to get transactions for all
accounts in one request.

By default, transactions from the last 7 days are returned. Use
`--lookback-days` to change that, or `--start-date` and `--end-date` for a
specific range. With `--end-date` alone, `--lookback-days` counts back from
that date instead of today. Both dates are included.

Dates use your system's time zone, both in the options and in the table. Use
`--timezone` to choose another, for example `--timezone Europe/London`.
SimpleFIN Bridge selects
transactions by when they happened (`transacted_at`), not when they posted, so
the table shows that date when it's available and the posting date otherwise.
SimpleFIN Bridge limits each request to 90 days and caps longer ranges.

<!-- [[[cog
import cog
from simplefin import cli
from click.testing import CliRunner
runner = CliRunner()
result = runner.invoke(cli, ["transactions", "Demo Savings", "--lookback-days", 1])
cog.out(
    "```\n❯ simplefin transactions \"Demo Savings\"\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin transactions "Demo Savings"
      Transactions for SimpleFIN Savings       
           Account ID: Demo Savings            
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┓
┃ Date        ┃ Payee               ┃ Amount  ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━┩
│ 21 Dec 2026 │ John's Fishin Shack │ -105.50 │
│ 21 Dec 2026 │ Grocery store       │ -35.50  │
│ 22 Dec 2026 │ John's Fishin Shack │ -110.00 │
│ 22 Dec 2026 │ Grocery store       │ -30.00  │
└─────────────┴─────────────────────┴─────────┘
```
<!-- [[[end]]] -->

##### JSON output

<!-- [[[cog
import cog
from simplefin import cli
from click.testing import CliRunner
runner = CliRunner()
result = runner.invoke(cli, ["transactions", "Demo Savings", "--format", "json", "--lookback-days", 1])
cog.out(
    "```\n❯ simplefin transactions \"Demo Savings\" --format json\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin transactions "Demo Savings" --format json
{
    "errors": [],
    "accounts": [
        {
            "id": "Demo Savings",
            "name": "SimpleFIN Savings",
            "currency": "USD",
            "balance": "114685.51",
            "available-balance": "114685.51",
            "balance-date": 1797811200,
            "transactions": [
                {
                    "id": "1797688800",
                    "posted": 1797688800,
                    "amount": "-95.50",
                    "description": "Fishing bait",
                    "payee": "John's Fishin Shack",
                    "memo": "JOHNS FISHIN SHACK BAIT",
                    "transacted_at": 1797688800,
                    "mcc": "5812"
                },
                {
                    "id": "1797717600",
                    "posted": 1797717600,
                    "amount": "-45.50",
                    "description": "Grocery store",
                    "payee": "Grocery store",
                    "memo": "LOCAL GROCER STORE #1133",
                    "transacted_at": 1797717600,
                    "mcc": "5411"
                },
                {
                    "id": "1797775200",
                    "posted": 1797775200,
                    "amount": "-100.00",
                    "description": "Fishing bait",
                    "payee": "John's Fishin Shack",
                    "memo": "JOHNS FISHIN SHACK BAIT",
                    "transacted_at": 1797775200,
                    "mcc": "5812"
                },
                {
                    "id": "1797804000",
                    "posted": 1797804000,
                    "amount": "-40.00",
                    "description": "Grocery store",
                    "payee": "Grocery store",
                    "memo": "LOCAL GROCER STORE #1133",
                    "transacted_at": 1797804000,
                    "mcc": "5411"
                },
                {
                    "id": "1797861600",
                    "posted": 1797861600,
                    "amount": "-105.50",
                    "description": "Fishing bait",
                    "payee": "John's Fishin Shack",
                    "memo": "JOHNS FISHIN SHACK BAIT",
                    "transacted_at": 1797861600,
                    "mcc": "5812"
                },
                {
                    "id": "1797890400",
                    "posted": 1797890400,
                    "amount": "-35.50",
                    "description": "Grocery store",
                    "payee": "Grocery store",
                    "memo": "LOCAL GROCER STORE #1133",
                    "transacted_at": 1797890400,
                    "mcc": "5411"
                }
            ],
            "holdings": [
                {
                    "id": "25bc4910-4cb4-437b-9924-ee98003651c5",
                    "created": 345427200,
                    "cost_basis": "55.00",
                    "currency": "USD",
                    "description": "Shares of Apple",
                    "market_value": "105884.8",
                    "purchase_price": "0.10",
                    "shares": "550.0",
                    "symbol": "AAPL"
                }
            ],
            "org": {
                "domain": "beta-bridge.simplefin.org",
                "name": "SimpleFIN Demo",
                "sfin-url": "https://beta-bridge.simplefin.org/simplefin",
                "url": "https://beta-bridge.simplefin.org",
                "id": "simplefin.demoorg"
            }
        }
    ]
}
```
<!-- [[[end]]] -->

##### All accounts

<!-- [[[cog
import cog
from simplefin import cli
from click.testing import CliRunner
runner = CliRunner()
result = runner.invoke(cli, ["transactions", "--lookback-days", 1])
cog.out(
    "```\n❯ simplefin transactions\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin transactions
      Transactions for SimpleFIN Savings       
           Account ID: Demo Savings            
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┓
┃ Date        ┃ Payee               ┃ Amount  ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━┩
│ 21 Dec 2026 │ John's Fishin Shack │ -105.50 │
│ 21 Dec 2026 │ Grocery store       │ -35.50  │
│ 22 Dec 2026 │ John's Fishin Shack │ -110.00 │
│ 22 Dec 2026 │ Grocery store       │ -30.00  │
└─────────────┴─────────────────────┴─────────┘
      Transactions for SimpleFIN Checking      
           Account ID: Demo Checking           
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┓
┃ Date        ┃ Payee               ┃ Amount  ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━┩
│ 21 Dec 2026 │ John's Fishin Shack │ -137.74 │
│ 21 Dec 2026 │ Grocery store       │ -45.58  │
│ 22 Dec 2026 │ John's Fishin Shack │ -143.39 │
│ 22 Dec 2026 │ Grocery store       │ -39.93  │
└─────────────┴─────────────────────┴─────────┘
```
<!-- [[[end]]] -->

##### Pending transactions

Use `--pending` to include pending transactions when the server supports them.
The table displays `Pending` in place of a posting date for those rows.

<!-- [[[cog
import cog
from unittest import mock
from simplefin import cli
from simplefin.client import SimpleFINClient
from click.testing import CliRunner
runner = CliRunner()
get_transactions = SimpleFINClient.get_transactions
def with_pending(self, *args, **kwargs):
    # The demo bridge has no pending transactions, so mark the latest one pending
    resp = get_transactions(self, *args, **kwargs)
    latest = max(resp["accounts"][0]["transactions"], key=lambda txn: txn["posted"])
    latest.update(posted=0, pending=True)
    return resp
with mock.patch.object(SimpleFINClient, "get_transactions", with_pending):
    result = runner.invoke(cli, ["transactions", "Demo Savings", "--lookback-days", 1, "--pending"])
cog.out(
    "```\n❯ simplefin transactions \"Demo Savings\" --pending\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin transactions "Demo Savings" --pending
      Transactions for SimpleFIN Savings       
           Account ID: Demo Savings            
┏━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┓
┃ Date        ┃ Payee               ┃ Amount  ┃
┡━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━┩
│ 21 Dec 2026 │ John's Fishin Shack │ -105.50 │
│ 21 Dec 2026 │ Grocery store       │ -35.50  │
│ 22 Dec 2026 │ John's Fishin Shack │ -110.00 │
│ Pending     │ Grocery store       │ -30.00  │
└─────────────┴─────────────────────┴─────────┘
```
<!-- [[[end]]] -->

#### Get server information

`simplefin info [--format FORMAT]`

<!-- [[[cog
import cog
from simplefin import cli
from click.testing import CliRunner
runner = CliRunner()
result = runner.invoke(cli, ["info"])
cog.out(
    "```\n❯ simplefin info\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin info
   SimpleFIN Info   
┏━━━━━━━━━━┳━━━━━━━┓
┃ Field    ┃ Value ┃
┡━━━━━━━━━━╇━━━━━━━┩
│ versions │ 1.0   │
└──────────┴───────┘
```
<!-- [[[end]]] -->

##### JSON output

<!-- [[[cog
import cog
from simplefin import cli
from click.testing import CliRunner
runner = CliRunner()
result = runner.invoke(cli, ["info", "--format", "json"])
cog.out(
    "```\n❯ simplefin info --format json\n{}```".format(result.output)
)
]]] -->
```
❯ simplefin info --format json
{
    "versions": [
        "1.0"
    ]
}
```
<!-- [[[end]]] -->

### Errors and exit codes

Errors print a one-line message to stderr, and the command exits with one of
these codes:

| Code | Meaning |
| ---- | ------- |
| 0 | Success |
| 1 | Error, such as a missing or invalid access URL |
| 2 | Invalid command line usage |
| 3 | The setup token or access URL was rejected |
| 4 | Could not reach the SimpleFIN server |
| 5 | The SimpleFIN server returned an error or invalid response |

`simplefin --help` lists them too.
