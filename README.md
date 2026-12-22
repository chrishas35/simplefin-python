# SimpleFIN Python Library

`simplefin` is a Python client library and command-line interface for the
[SimpleFIN Bridge](https://beta-bridge.simplefin.org/) API, which gives
read-only access to your bank accounts, balances and transactions.

**Documentation:** <https://chrishas35.github.io/simplefin-python/>

## Installation

```
pip install simplefin
```

## Command line quickstart

Create an application connection in your SimpleFIN Bridge account and copy its
setup token. Then claim an Access URL and store it in your system keychain:

```
simplefin setup
```

List your accounts, and the last 7 days of transactions for all of them:

```
simplefin accounts
simplefin transactions
```

Add `--format json` or `--format csv` for machine-readable output. See the
[command line docs](https://chrishas35.github.io/simplefin-python/cli/commands/)
for every option.

## Library quickstart

A setup token can be claimed only once, so save the Access URL it returns:

```python
from simplefin import SimpleFINClient

access_url = SimpleFINClient.get_access_url(setup_token)

with SimpleFINClient(access_url) as client:
    for account in client.get_accounts():
        print(account.name, account.balance)
```

See the [library guide](https://chrishas35.github.io/simplefin-python/library/guide/)
for transactions, date ranges and error handling.
