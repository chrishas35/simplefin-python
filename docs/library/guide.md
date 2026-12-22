# Library guide

The `simplefin` package includes `SimpleFINClient`, a client for the SimpleFIN
Bridge API. This guide covers connecting to SimpleFIN Bridge, reading accounts
and transactions, choosing which transactions to fetch, and handling errors.
The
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

## Read accounts and transactions

The client returns typed models rather than dictionaries. `get_accounts`
returns a list of `Account`s, each with its balance, its `Connection` and the
`Organization` it's held at:

```python
with SimpleFINClient(access_url) as client:
    for account in client.get_accounts():
        print(account.org.name, account.name, account.balance, account.currency)
```

A connection is one login to an institution. Someone with two logins at the
same bank has two connections, so use `account.connection.name`, such as
`My Bank - Jill`, to tell their accounts apart.

`get_account` returns one `Account`, or `None` when there's no account with
that ID.

`get_transactions` returns an `AccountSet`. Its `accounts` each hold their
`transactions`:

```python
with SimpleFINClient(access_url) as client:
    response = client.get_transactions()
    for account in response.accounts:
        for txn in account.transactions:
            print(txn.transacted_at or txn.posted, txn.payee, txn.amount)
```

The models convert SimpleFIN's values to Python types:

- **Money is a `Decimal`**, never a `float`, so amounts keep the digits the
  server sent. `Decimal("-50.00")` prints as `-50.00`.
- **Times are `datetime`s in UTC.** Use `astimezone()` to convert them, for
  example `txn.posted.astimezone().date()` for the date in your system's time
  zone.
- **Pending transactions** have `pending` set and, until they post, a `posted`
  of `None`.
- **Missing fields are `None`**, or empty for `transactions`, `holdings` and
  `extra`. Only an account's `id` is required, so any other field can be
  `None` if the server leaves it out.

The client asks for version 2 of the SimpleFIN protocol. Servers that don't
support it send version 1 responses, which the models read too. Those have no
connections, so each account's `conn_id` is `None` and its `connection` fields
are all `None`, but `org` is still filled in.

SimpleFIN Bridge also reports investment `holdings` for some accounts. Data
that the protocol doesn't define, which some institutions send, is in each
account's and transaction's `extra`.

Every model keeps the object it was built from, unchanged, in `raw`. Use it to
store or pass on exactly what SimpleFIN sent:

```python
import json

with SimpleFINClient(access_url) as client:
    response = client.get_transactions()
    print(json.dumps(response.raw))
```

The models are frozen dataclasses, so they can't be changed once created.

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
| `UnexpectedResponseError` | The server's response can't be read as SimpleFIN data, such as an account with no ID or a balance that isn't a number. |
| `httpx.HTTPStatusError` | The server returned an error status. A 401 or 403 usually means the Access URL was revoked. |
| `httpx.TransportError` | The server couldn't be reached, for example because of a timeout or a DNS failure. |

`ClientNotInitializedError`, `InvalidSetupTokenError` and
`UnexpectedResponseError` are subclasses of `SimpleFINError`. The `httpx` exceptions come from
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

Each problem is a `ResponseError`. It's data in the response, not an
exception. `str()` gives its `message`, which is meant for your users, so
sanitize it before displaying it, for example in HTML. It also has:

- **`code`**, such as `con.auth` for a connection that needs
  re-authenticating.
- **`category`**, the part of the code before the dot: `gen` for a general
  problem, `con` for a connection and `act` for an account. Handle a code you
  don't recognize by its category, as the protocol asks.
- **`conn_id`** or **`account_id`**, naming the connection or account the
  problem is about.

```python
with SimpleFINClient(access_url) as client:
    response = client.get_transactions()
    connections = {c.id: c for c in response.connections}
    for error in response.errors:
        if error.category == "con" and error.conn_id in connections:
            print(f"Reconnect {connections[error.conn_id].name}: {error}")
```

Servers that only support version 1 send each problem as a message alone, so
its `code` and `category` are `None`.

The `AccountSet` from `get_transactions` also has the problems from that
response in its `errors`.
