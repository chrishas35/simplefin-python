# SimpleFIN for Python

`simplefin` is a Python client library and command-line interface for the
[SimpleFIN Bridge](https://beta-bridge.simplefin.org/) API, which gives
read-only access to your bank accounts, balances and transactions.

## Installation

```
pip install simplefin
```

## Command line interface

- [Set up](cli/setup.md) the CLI with a setup token from your SimpleFIN Bridge
  account.
- [Commands](cli/commands.md) lists accounts, transactions and server
  information as tables, JSON or CSV.
- [Errors and exit codes](cli/errors.md) explains what the CLI prints and
  returns when something goes wrong.

## Python library

- The [guide](library/guide.md) covers creating a client, reading accounts
  and transactions, choosing a date range and handling errors.
- The [API reference](library/reference.md) documents the client's methods,
  the models it returns and its exceptions.

To work on `simplefin` itself, see the
[contributing guide](https://github.com/chrishas35/simplefin-python/blob/main/CONTRIBUTING.md).
