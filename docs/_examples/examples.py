"""Generate the docs examples from saved SimpleFIN demo bridge responses.

The cog blocks in the docs pages run the CLI against the responses in
docs/_examples/demo-responses through httpx.MockTransport, so every run gives
the same output without network access. To refresh the examples with newer demo
data, re-save the responses and then regenerate the pages:

    uv run python docs/_examples/examples.py refresh
    uv run cog -r -I docs/_examples docs/cli/*.md

`check` compares the shape of the saved responses, and of the test fixtures,
with live responses from the demo bridge, and fails when the bridge adds,
removes or retypes a field:

    uv run python docs/_examples/examples.py check
"""

import argparse
import datetime as dt
import json
import sys
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from unittest import mock

import httpx
from click.testing import CliRunner

from simplefin.client import PROTOCOL_VERSION

DEMO_ACCESS_URL = "https://demo:demo@beta-bridge.simplefin.org/simplefin"
ROOT = Path(__file__).parent.parent
RESPONSES = Path(__file__).parent / "demo-responses"
FIXTURES = ROOT / "tests" / "fixtures"

# The request behind each saved response: its path and its query parameters,
# leaving out the version and the dates, which the mock transport ignores
REQUESTS: dict[str, tuple[str, dict[str, str]]] = {
    "info": ("/info", {}),
    "accounts": ("/accounts", {"balances-only": "1"}),
    "account": ("/accounts", {"account": "Demo Savings", "balances-only": "1"}),
    "transactions": ("/accounts", {"account": "Demo Savings"}),
    "transactions-all": ("/accounts", {}),
    "transactions-pending": ("/accounts", {"account": "Demo Savings", "pending": "1"}),
}
IGNORED_PARAMS = {"version", "start-date", "end-date"}

# The saved responses that the docs examples use
EXAMPLES = [
    "info",
    "accounts",
    "transactions",
    "transactions-all",
    "transactions-pending",
]
# The test fixtures, which keep their own values but should match the live shape
FIXTURE_REQUESTS = ["info", "accounts", "account", "transactions"]


def handle(request: httpx.Request) -> httpx.Response | None:
    """Answer a request with the saved response for it, if there is one."""
    path = request.url.path.removeprefix(httpx.URL(DEMO_ACCESS_URL).path)
    params = {k: v for k, v in request.url.params.items() if k not in IGNORED_PARAMS}
    for name in EXAMPLES:
        if REQUESTS[name] == (path, params):
            return httpx.Response(200, text=(RESPONSES / f"{name}.json").read_text())
    return None


@contextmanager
def saved_responses() -> Generator[CliRunner]:
    """Yield a CLI runner whose requests get the saved responses.

    Raises when the CLI made a request with no saved response, so cog fails
    instead of writing the error into the docs.
    """
    missing: list[httpx.URL] = []

    def respond(request: httpx.Request) -> httpx.Response:
        response = handle(request)
        if response is None:
            missing.append(request.url)
            return httpx.Response(404)
        return response

    transport = httpx.MockTransport(respond)
    runner = CliRunner(
        env={
            "SIMPLEFIN_ACCESS_URL": DEMO_ACCESS_URL,
            # Fix the width and keep color codes out of rich's output
            "COLUMNS": "80",
            "FORCE_COLOR": None,
        }
    )
    with mock.patch.object(httpx, "Client", partial(httpx.Client, transport=transport)):
        yield runner
    if missing:
        raise LookupError(f"No saved response for {', '.join(map(str, missing))}")


def fetch(client: httpx.Client, name: str) -> dict:
    """Request a saved response's live version from the demo bridge."""
    path, params = REQUESTS[name]
    query: dict[str, str | int] = {**params}
    if path == "/accounts":
        query["version"] = PROTOCOL_VERSION
        if "balances-only" not in params:
            # Transactions from the start of yesterday, in UTC like the examples
            today = dt.datetime.now(dt.UTC).date()
            yesterday = dt.datetime.combine(today - dt.timedelta(days=1), dt.time.min)
            query["start-date"] = int(yesterday.replace(tzinfo=dt.UTC).timestamp())
    response = client.get(path, params=query)
    response.raise_for_status()
    return response.json()


def demo_client() -> httpx.Client:
    url = httpx.URL(DEMO_ACCESS_URL)
    return httpx.Client(
        base_url=url.copy_with(userinfo=b""),
        auth=httpx.BasicAuth(url.username, url.password),
        # The demo bridge can take several seconds per request
        timeout=60,
    )


def refresh() -> None:
    """Save the demo bridge's current responses for the docs examples."""
    with demo_client() as client:
        for name in EXAMPLES:
            resp = fetch(client, name)
            if name == "transactions-pending":
                transactions = resp["accounts"][0]["transactions"]
                if not any(txn.get("pending") for txn in transactions):
                    # The demo bridge has no pending transactions, so mark the
                    # latest one pending
                    latest = max(transactions, key=lambda txn: txn["posted"])
                    latest.update(posted=0, pending=True)
            path = RESPONSES / f"{name}.json"
            path.write_text(json.dumps(resp, indent=2, ensure_ascii=False) + "\n")
            print(f"Saved {path.relative_to(ROOT)}")


def shape(value: object, path: str = "") -> set[str]:
    """Return the field paths in a JSON value, each with its type.

    List items are merged, so a field present in any item is in the shape.
    """
    paths = {f"{path or '.'}: {type(value).__name__}"}
    if isinstance(value, dict):
        for key, item in value.items():
            paths |= shape(item, f"{path}.{key}")
    elif isinstance(value, list):
        for item in value:
            paths |= shape(item, f"{path}[]")
    return paths


def check() -> bool:
    """Compare the saved responses' shapes with the demo bridge's responses."""
    saved = [(RESPONSES / f"{name}.json", name) for name in EXAMPLES]
    saved += [(FIXTURES / f"{name}.json", name) for name in FIXTURE_REQUESTS]
    live: dict[str, set[str]] = {}
    ok = True
    with demo_client() as client:
        for path, name in saved:
            if name not in live:
                live[name] = shape(fetch(client, name))
            expected = live[name]
            actual = shape(json.loads(path.read_text()))
            if name == "transactions-pending":
                # refresh adds the pending flag when the bridge has none
                pending = ".accounts[].transactions[].pending: bool"
                actual.discard(pending)
                expected = expected - {pending}
            if actual == expected:
                print(f"{path.relative_to(ROOT)}: OK")
                continue
            ok = False
            print(f"{path.relative_to(ROOT)}: differs from the demo bridge")
            for field in sorted(expected - actual):
                print(f"  missing: {field}")
            for field in sorted(actual - expected):
                print(f"  not in the bridge's response: {field}")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["refresh", "check"])
    args = parser.parse_args()
    if args.command == "refresh":
        refresh()
    elif not check():
        sys.exit(1)


if __name__ == "__main__":
    main()
