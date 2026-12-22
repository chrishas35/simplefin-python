# Library guide

The `simplefin` package includes `SimpleFINClient`, a client for the SimpleFIN
Bridge API, and `AsyncSimpleFINClient`, its asynchronous twin. This guide
covers connecting to SimpleFIN Bridge, reading accounts and transactions,
choosing which transactions to fetch, retrying failed requests, using the
async client, and handling errors. The [API reference](reference.md) documents
every method and argument.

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

## Retry failed requests

SimpleFIN Bridge limits how often you can send requests, and sometimes
returns a temporary error. By default the client sends each request once.
Pass `retries` to try again:

```python
with SimpleFINClient(access_url, retries=3) as client:
    accounts = client.get_accounts()
```

With `retries=3`, a request is sent up to four times. The client retries when:

- **The status is 429, 500, 502, 503 or 504.** Other statuses, such as 401 or
  404, won't change on a second try, so they raise at once.
- **The request times out or the connection fails.** This covers
  `httpx.TimeoutException`, `httpx.NetworkError` and
  `httpx.RemoteProtocolError`.

Some things to know about retries:

- **Only reads retry.** Every request the client makes is a GET, which is safe
  to repeat. `get_access_url` sends a POST to claim a setup token, and never
  retries.
- **Waits grow each time.** The client waits up to 0.5 seconds before the
  first retry, then up to 1, 2, 4 and so on, picking a random time in that
  range so many clients don't retry together.
- **`Retry-After` wins.** If the server sends a `Retry-After` header, as
  seconds or an HTTP date, the client waits that long instead.
- **A long `Retry-After` stops retrying.** If the server asks for more than 60
  seconds, the client doesn't retry. Trying again sooner would only be
  refused, so it raises the error right away.
- **Retries count against your limit.** Each retry is a request that counts
  toward SimpleFIN Bridge's request limit, so keep `retries` small.
- **The last error is raised.** When every try fails, you get the same
  `httpx.HTTPStatusError` or `httpx.TransportError` as without retries.
- **A client you pass in retries too.** `retries` applies to requests made
  through `http_client`.

The clients log each retry as a warning on the `simplefin.client` logger,
with the request's path but not its URL, so the Access URL's credentials stay
out of your logs.

## Use the async client

`AsyncSimpleFINClient` is for async apps, where a blocking request would stall
the event loop. It has the same arguments, methods, return types and
exceptions as `SimpleFINClient`, except that the methods are coroutines, and it
sends requests with an `httpx.AsyncClient`. Use it with `async with`, or call
`await client.aclose()` when you're done:

```python
import asyncio

from simplefin import AsyncSimpleFINClient


async def main() -> None:
    async with AsyncSimpleFINClient(access_url, retries=3) as client:
        accounts = await client.get_accounts()
        # Fetch every account's transactions at once
        results = await asyncio.gather(
            *(client.get_transactions(account.id) for account in accounts)
        )
    for account_set in results:
        for account in account_set.accounts:
            print(account.name, len(account.transactions))


asyncio.run(main())
```

Some things to know about the async client:

- **Claiming a setup token is async too.** Use
  `await AsyncSimpleFINClient.get_access_url(setup_token)` so the claim
  doesn't block the event loop. It's a static method, like the sync one.
- **Retries wait with `asyncio.sleep`.** Other tasks keep running during a
  retry's wait. Retries behave as described in
  [Retry failed requests](#retry-failed-requests).
- **`errors` is per client.** Requests that run at the same time share
  `client.errors`, which holds the errors from whichever response arrived
  last. Read `AccountSet.errors` from each result when you need them per
  request.
- **Mind the request limit.** Sending many requests at once spends your
  SimpleFIN Bridge request limit just as fast as sending them in turn.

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
