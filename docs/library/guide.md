# Library guide

The `simplefin` package includes `SimpleFINClient`, a client for the SimpleFIN
Bridge API. This guide covers connecting to SimpleFIN Bridge, choosing which
transactions to fetch, and handling errors. The
[API reference](reference.md) documents every method and argument.

## Create a client

SimpleFIN Bridge gives each application a *setup token*. Claim it once to get
an *Access URL*, which holds the credentials for every later request:

```python
from simplefin import SimpleFINClient

access_url = SimpleFINClient.get_access_url(setup_token)
```

A setup token can only be claimed once, so store the Access URL securely, for
example in your system keychain or a secret manager. Claiming it again raises
`InvalidSetupTokenError`.

Then create a client with the Access URL. Use it as a context manager so its
HTTP connection is closed when you're done:

```python
with SimpleFINClient(access_url) as client:
    accounts = client.get_accounts()
```

The client keeps the Access URL's credentials out of request URLs, so they
don't appear in exception messages, tracebacks or logs.

## Choose a date range

`get_transactions` returns transactions for one account, or for every account
when you leave out the account ID. Pass `start_date` and `end_date` as
`datetime.date` values to choose a range. Both dates are included:

```python
import datetime as dt

with SimpleFINClient(access_url) as client:
    response = client.get_transactions(
        "ACT-...",
        start_date=dt.date(2026, 12, 1),
        end_date=dt.date(2026, 12, 15),
    )
```

Each date starts at midnight in your system's time zone. Pass `tz` to use
another, which also sets where each day ends:

```python
from zoneinfo import ZoneInfo

response = client.get_transactions(
    start_date=dt.date(2026, 12, 1),
    tz=ZoneInfo("Europe/London"),
)
```

Some things to know about ranges:

- Leave out both dates to get the server's default range.
- SimpleFIN Bridge selects transactions by when they happened, not when they
  posted.
- SimpleFIN Bridge limits each request to 90 days and shortens longer ranges.
- An `end_date` before `start_date` raises `ValueError`.

Pass `pending=True` to include pending transactions, when the server supports
them.

## Handle errors

The client raises these exceptions:

| Exception | When |
| --- | --- |
| `ClientNotInitializedError` | A request was made by a client created without an Access URL. |
| `InvalidSetupTokenError` | `get_access_url` was given a setup token that was rejected, for example because it was already claimed. |
| `httpx.HTTPStatusError` | The server returned an error status. A 401 or 403 usually means the Access URL was revoked. |
| `httpx.TransportError` | The server couldn't be reached, for example because of a timeout or a DNS failure. |

`ClientNotInitializedError` and `InvalidSetupTokenError` are subclasses of
`SimpleFINError`. The `httpx` exceptions come from
[HTTPX](https://www.python-httpx.org/exceptions/), which the client uses for
requests.

### Problems SimpleFIN reports

A request can succeed while SimpleFIN still reports a problem, such as a bank
connection that needs re-authenticating. That account's data may then be
missing or out of date. The client logs each problem as a warning, on the
`simplefin.client` logger, and keeps the problems from the latest accounts or
transactions request in `errors`:

```python
with SimpleFINClient(access_url) as client:
    accounts = client.get_accounts()
    for error in client.errors:
        print(f"SimpleFIN reported a problem: {error}")
```
