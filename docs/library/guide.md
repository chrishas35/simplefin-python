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
returns a list of `Account`s, each with its balance and the `Organization` it's
held at:

```python
with SimpleFINClient(access_url) as client:
    for account in client.get_accounts():
        print(account.org.name, account.name, account.balance, account.currency)
```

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

## Sync to your own database

To keep your own copy of your transactions, call `sync` instead of choosing
date ranges yourself. It returns the transactions posted since the last sync,
without the ones you already have. You keep the state between syncs: `sync`
takes the `SyncState` from the last sync and returns a new one in its result.

This example stores transactions in SQLite and the state in a JSON file. The
first run fetches the last 90 days, and each run after that adds only what's
new:

```python
import json
import sqlite3
from pathlib import Path

from simplefin import SimpleFINClient, SyncState

state_file = Path("sync-state.json")
state = (
    SyncState.from_dict(json.loads(state_file.read_text()))
    if state_file.exists()
    else None
)

db = sqlite3.connect("transactions.db")
db.execute(
    "CREATE TABLE IF NOT EXISTS transactions"
    " (account_id TEXT, id TEXT, posted TEXT, amount TEXT, description TEXT,"
    " PRIMARY KEY (account_id, id))"
)

with SimpleFINClient(access_url) as client:
    result = client.sync(state)

for error in result.errors:
    print(f"SimpleFIN reported a problem: {error}")

with db:  # one transaction: all of the rows, or none
    db.executemany(
        "INSERT OR IGNORE INTO transactions VALUES (?, ?, ?, ?, ?)",
        [
            (account_id, t.id, t.posted.isoformat(), str(t.amount), t.description)
            for account_id, t in result.new
        ],
    )

# Save the state only after the rows are stored
state_file.write_text(json.dumps(result.state.to_dict()))
print(f"{len(result.new)} new transactions")
```

Store the new state only after you've stored the transactions. If your program
stops in between, the next sync fetches the same transactions again, so make
storing them safe to repeat, as the primary key does here.

How it works:

- **The cursor and the overlap.** For each account the state holds a cursor
  and the IDs of the transactions near it. Each sync fetches from 7 days before
  the earliest cursor, because institutions post late and backdate, and drops
  the IDs it has seen, so a transaction that posts more than 7 days late is
  missed. Pass `overlap` to change the 7 days: a larger one takes full effect from the
  following sync, because the state has already forgotten the older IDs. The state stays small, because it
  forgets IDs too old to come back.
- **IDs are per account.** A transaction ID is only unique within its account,
  so `new` holds `(account_id, transaction)` pairs, and you should key your
  rows on both.
- **Pending transactions** aren't deduplicated or remembered, and they don't
  move the cursor. Pass `include_pending=True` and they come back in
  `result.pending`, a snapshot to replace the pending rows you stored. When one
  posts, it appears in `new`, possibly with a different ID than it had while
  pending.
- **The 90 day limit.** SimpleFIN Bridge returns at most 90 days in a request.
  The first sync, and the first time an account appears, fetch the last 90
  days: use `get_transactions` with date ranges for anything older.
  `result.truncated` is true if an account's cursor is older than the limit,
  which happens after a long gap between syncs or a long run of errors, so you
  may be missing transactions.
- **Errors.** `result.errors` has the problems SimpleFIN reported, such as a
  connection that needs re-authenticating. SimpleFIN doesn't say which account
  a problem is for, so the sync doesn't try to. Instead, a sync that comes back
  with errors moves a cursor only to its account's newest transaction, not to
  the time of the sync. A stale account can't skip past data it never
  delivered, and the next sync, after you fix the connection, fetches what it
  missed, within the 90 days.
- **Requests.** A sync makes one request. It makes another for each account
  that's new to the state, when the first request didn't go back far enough for
  it. If that request doesn't return the account, the account is left out of the
  result and the state, and the next sync tries again: check `errors`. SimpleFIN Bridge limits how many requests you can make in a day, so sync
  a few times a day, not in a loop.

`sync` is a method on the client, and the state and merge logic is in plain
functions that do no I/O, so it can be reused with another kind of client.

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

The `AccountSet` from `get_transactions` also has the problems from that
response in its `errors`.
