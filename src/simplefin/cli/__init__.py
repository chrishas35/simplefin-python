import csv
import datetime as dt
import json
import logging
import os
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# from datetime import date
import click
import httpx
import keyring
from keyring.errors import PasswordDeleteError
from rich.cells import cell_len
from rich.console import Console
from rich.table import Table
from rich.text import Text

from simplefin.client import InvalidSetupTokenError, SimpleFINClient, SimpleFINError
from simplefin.client import logger as client_logger

DEFAULT_LOOKBACK_DAYS = 7

# Exit codes, documented in the README. Click uses 1 for ClickException and 2
# for usage errors.
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_NETWORK = 4
EXIT_SERVER = 5

ACCESS_URL_ENV_VAR = "SIMPLEFIN_ACCESS_URL"
KEYRING_SERVICE = "simplefin-python"
KEYRING_USERNAME = "access_url"

# Commands print the server's errors themselves, after their output, so this
# keeps Python's last-resort handler from also printing the client's warnings.
# It only covers the client's logger, and records still propagate to any
# handlers an application configures.
_silence_client_warnings = logging.NullHandler()


def epoch_to_date(epoch: int, tz: dt.tzinfo | None = None) -> dt.date:
    """Return the date of a Unix timestamp in tz, or in the system time zone."""
    return dt.datetime.fromtimestamp(epoch, tz).date()


def parse_timezone(
    ctx: click.Context, param: click.Parameter, value: str | None
) -> ZoneInfo | None:
    if value is None:
        return None
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise click.BadParameter(f"unknown time zone {value!r}") from None


class DateTimeEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, dt.datetime):
            return o.isoformat()
        return super().default(o)


class AuthError(click.ClickException):
    exit_code = EXIT_AUTH


class NetworkError(click.ClickException):
    exit_code = EXIT_NETWORK


class ServerError(click.ClickException):
    exit_code = EXIT_SERVER


class SimpleFINGroup(click.Group):
    """Turn client and HTTP errors into one-line messages and exit codes."""

    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except InvalidSetupTokenError:
            raise AuthError(
                "The setup token was rejected. Setup tokens can only be used "
                "once, so create a new one in SimpleFIN Bridge."
            ) from None
        except SimpleFINError as e:
            raise click.ClickException(str(e)) from None
        except httpx.HTTPStatusError as e:
            response = e.response
            if response.status_code in (401, 403):
                raise AuthError(
                    "The SimpleFIN server denied access, so the access URL may "
                    "have been revoked. Run `simplefin setup` with a new setup token."
                ) from None
            raise ServerError(
                "The SimpleFIN server returned HTTP "
                f"{response.status_code} {response.reason_phrase}."
            ) from None
        # The access URL is the only URL requested outside of setup
        except (httpx.InvalidURL, httpx.UnsupportedProtocol):
            raise click.ClickException(
                "The access URL is invalid. Run `simplefin setup`, "
                f"or set {ACCESS_URL_ENV_VAR}."
            ) from None
        except httpx.TransportError as e:
            # Some errors, such as timeouts, can have an empty message
            raise NetworkError(
                f"Could not reach the SimpleFIN server: {str(e) or type(e).__name__}"
            ) from None
        except (httpx.RequestError, json.JSONDecodeError):
            raise ServerError(
                "The SimpleFIN server returned an invalid response."
            ) from None


@click.group(
    cls=SimpleFINGroup,
    epilog=f"""\b
Exit codes:
  {EXIT_ERROR}  Error, such as a missing or invalid access URL
  {EXIT_USAGE}  Invalid command line usage
  {EXIT_AUTH}  Setup token or access URL rejected
  {EXIT_NETWORK}  Could not reach the SimpleFIN server
  {EXIT_SERVER}  The SimpleFIN server returned an error or invalid response""",
)
def cli():
    client_logger.addHandler(_silence_client_warnings)


def echo_errors(client: SimpleFINClient) -> None:
    """Print the errors from the client's last response to stderr."""
    for error in client.errors:
        click.echo(f"Warning: {error}", err=True)


def load_access_url() -> str:
    """Return the access URL from the environment, or else from the keychain."""
    access_url = os.getenv(ACCESS_URL_ENV_VAR)
    if access_url:
        return access_url
    try:
        access_url = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
    # Backends such as Secret Service can raise errors keyring doesn't wrap
    except Exception as e:  # noqa: BLE001
        click.echo(f"Could not read the access URL from the keychain: {e}", err=True)
    if not access_url:
        raise click.ClickException(
            f"No access URL found. Run `simplefin setup`, or set {ACCESS_URL_ENV_VAR}."
        )
    return access_url


@cli.command()
@click.argument("account_id", type=str, required=False)
@click.option(
    "--format",
    type=click.Choice(["json", "table"], case_sensitive=False),
    default="table",
    help="Specify output format",
)
def holdings(account_id: str | None, format: str) -> None:
    """Show investment holdings for an account or all accounts."""
    client = SimpleFINClient(access_url=load_access_url())
    positions = client.get_holdings(account_id)
    echo_errors(client)

    if format == "json":
        click.echo(json.dumps(positions, indent=4))
        return

    console = Console()
    table = Table(title="SimpleFIN Holdings")
    table.add_column("Account ID")
    table.add_column("Symbol")
    table.add_column("Description")
    table.add_column("Shares")
    table.add_column("Market value")
    table.add_column("Currency")
    for account, entries in positions.items():
        for position in entries:
            values = (
                position.get(key)
                for key in (
                    "symbol",
                    "description",
                    "shares",
                    "market_value",
                    "currency",
                )
            )
            table.add_row(
                Text(account),
                *(Text(str(value) if value is not None else "") for value in values),
            )
    if table.row_count:
        console.print(table)
    else:
        console.print("No holdings found")


@cli.command()
@click.option(
    "--print",
    "print_url",
    is_flag=True,
    help="Print the access URL instead of storing it in the keychain",
)
def setup(print_url: bool) -> None:
    setup_token = click.prompt("Please provide your setup token", type=str)
    try:
        access_url = SimpleFINClient.get_access_url(setup_token)
    # A token that isn't base64 for an HTTP URL was never valid
    except (ValueError, httpx.InvalidURL, httpx.UnsupportedProtocol):
        raise AuthError(
            "The setup token is not valid. Copy it again from SimpleFIN Bridge."
        ) from None

    console = Console()
    if not print_url:
        try:
            keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, access_url)
        # The token is already claimed, so fall back to printing on any error
        except Exception as e:  # noqa: BLE001
            console.print(f"\nCould not store the access URL in the keychain: {e}")
        else:
            console.print("\nAccess URL stored in the keychain.")
            return

    # Setup tokens can only be claimed once, so this is the only chance to save it
    console.print(f"\nAccess URL: {access_url}\n")
    console.print(
        f"Store it securely and set {ACCESS_URL_ENV_VAR} to use it, "
        "as setup tokens are not reusable."
    )


def access_url_stored() -> bool:
    """Return whether the keychain may hold an access URL."""
    try:
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME) is not None
    except Exception:  # noqa: BLE001
        # The entry can't be ruled out if the keychain can't be read
        return True


@cli.command()
def logout() -> None:
    """Remove the access URL from the keychain."""
    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USERNAME)
    except Exception as e:  # noqa: BLE001
        # macOS raises PasswordDeleteError when deletion is refused, not only
        # when nothing is stored, so check that the entry is really missing
        if not isinstance(e, PasswordDeleteError) or access_url_stored():
            raise click.ClickException(
                f"Could not remove the access URL from the keychain: {e}"
            ) from None
        click.echo("No access URL is stored in the keychain.")
    else:
        click.echo("Access URL removed from the keychain.")
    if os.getenv(ACCESS_URL_ENV_VAR):
        click.echo(f"{ACCESS_URL_ENV_VAR} is still set and will be used.")


@cli.command()
@click.option(
    "--format",
    type=click.Choice(["json", "table", "csv"], case_sensitive=False),
    default="table",
    help="Specify output format",
)
def accounts(format: str) -> None:
    c = SimpleFINClient(access_url=load_access_url())
    accounts = c.get_accounts()

    if format == "csv":
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(["account_id", "institution", "name", "currency", "balance"])
        for account in accounts:
            writer.writerow(
                [
                    account["id"],
                    account["org"]["name"],
                    account["name"],
                    account["currency"],
                    account["balance"],
                ]
            )
    elif format == "json":
        click.echo(json.dumps(accounts, indent=4, cls=DateTimeEncoder))
    else:
        table = Table(title="SimpleFIN Accounts")
        table.add_column("Institution")
        table.add_column("Account")
        table.add_column("Balance")
        table.add_column("Account ID")

        for account in accounts:
            table.add_row(
                account["org"]["name"],
                account["name"],
                str(account["balance"]),
                account["id"],
            )

        console = Console()
        console.print(table)
    echo_errors(c)


@cli.command()
@click.argument("account_id", type=str, required=False)
@click.option(
    "lookback_days",
    "--lookback-days",
    type=click.IntRange(min=0),
    help="Number of days before the end date (or today) to include "
    f"[default: {DEFAULT_LOOKBACK_DAYS}]",
)
@click.option(
    "--start-date",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    metavar="YYYY-MM-DD",
    help="First day of transactions to include",
)
@click.option(
    "--end-date",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    metavar="YYYY-MM-DD",
    help="Last day of transactions to include",
)
@click.option(
    "--format",
    type=click.Choice(["json", "table", "csv"], case_sensitive=False),
    default="table",
    help="Specify output format",
)
@click.option("--pending", is_flag=True, help="Include pending transactions")
@click.option(
    "--timezone",
    "tz",
    callback=parse_timezone,
    metavar="NAME",
    help="Time zone for dates, such as America/Chicago [default: the system time zone]",
)
def transactions(
    account_id: str | None,
    format: str,
    lookback_days: int | None,
    start_date: dt.datetime | None,
    end_date: dt.datetime | None,
    pending: bool,
    tz: ZoneInfo | None,
) -> None:
    if start_date is not None and lookback_days is not None:
        raise click.UsageError("Use --start-date or --lookback-days, not both")
    end = end_date.date() if end_date is not None else None
    if start_date is not None:
        start = start_date.date()
    else:
        days = DEFAULT_LOOKBACK_DAYS if lookback_days is None else lookback_days
        # Look back from the end date when there is one, otherwise from today
        anchor = end if end is not None else dt.datetime.now(tz).date()
        start = anchor - dt.timedelta(days=days)
    if end is not None and end < start:
        raise click.UsageError("--end-date must not be before the start date")

    c = SimpleFINClient(access_url=load_access_url())
    resp = c.get_transactions(
        account_id, start_date=start, end_date=end, pending=pending, tz=tz
    )

    if format == "csv":
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(
            [
                "account_id",
                "transaction_id",
                "posted",
                "payee",
                "description",
                "amount",
                "currency",
            ]
        )
        for account in resp["accounts"]:
            for txn in account.get("transactions", []):
                writer.writerow(
                    [
                        account["id"],
                        txn["id"],
                        epoch_to_date(txn["posted"], tz).isoformat()
                        if txn["posted"]
                        else "",
                        txn.get("payee"),
                        txn.get("description"),
                        txn["amount"],
                        account["currency"],
                    ]
                )
    elif format == "json":
        click.echo(json.dumps(resp, indent=4))
    else:
        console = Console()
        # Transactions are optional on an account, and empty accounts get no table
        accounts = [a for a in resp["accounts"] if a.get("transactions")]
        if not accounts:
            console.print("No transactions found")

        for account in accounts:
            name_line = f"Transactions for {account['name']}"
            id_line = f"Account ID: {account['id']}"
            # Rich wraps a title to the table's width, so widen narrow tables to
            # fit it, with two columns of margin on each side
            table = Table(
                title=Text.assemble(f"{name_line}\n", (id_line, "dim")),
                min_width=max(cell_len(name_line), cell_len(id_line)) + 4,
            )
            table.add_column("Date")
            table.add_column("Payee")
            table.add_column("Amount")

            for txn in account["transactions"]:
                posted = txn["posted"]
                # SimpleFIN Bridge filters date ranges on transacted_at, which
                # is also the date a bank statement shows, so prefer it
                date = (
                    "Pending"
                    if txn.get("pending") is True or posted == 0
                    else epoch_to_date(txn.get("transacted_at") or posted, tz).strftime(
                        "%d %b %Y"
                    )
                )
                table.add_row(
                    date, txn.get("payee") or txn["description"], str(txn["amount"])
                )

            console.print(table)
    echo_errors(c)


@cli.command()
@click.option(
    "--format",
    type=click.Choice(["json", "table"], case_sensitive=False),
    default="table",
    help="Specify output format",
)
def info(format: str) -> None:
    c = SimpleFINClient(access_url=load_access_url())
    info = c.get_info()
    if format == "json":
        click.echo(json.dumps(info, indent=4))
    else:
        table = Table(title="SimpleFIN Info")
        table.add_column("Field")
        table.add_column("Value")

        for field, value in info.items():
            if isinstance(value, list):
                value = ", ".join(str(v) for v in value)
            table.add_row(field, str(value))

        console = Console()
        console.print(table)


if __name__ == "__main__":
    cli()
