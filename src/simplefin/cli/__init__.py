import datetime as dt
import json
import os

# from datetime import date
import click
from rich.console import Console
from rich.pretty import pprint
from rich.table import Table
from rich.text import Text

from simplefin.client import SimpleFINClient


def epoch_to_datetime(epoch: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(epoch, tz=dt.UTC)


class DateTimeEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, dt.datetime):
            return o.isoformat()
        return super().default(o)


@click.group()
def cli():
    pass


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
    client = SimpleFINClient(access_url=os.getenv("SIMPLEFIN_ACCESS_URL"))
    positions = client.get_holdings(account_id)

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
def setup() -> None:
    setup_token = click.prompt("Please provide your setup token", type=str)
    access_url = SimpleFINClient.get_access_url(setup_token)

    console = Console()
    console.print(f"\nAccess URL: {access_url}\n")
    console.print(
        "For security reasons we do not store the access_url on disk for you."
    )
    console.print(
        "Please securely store for future usage of simplefin as setup tokens are not reusable."
    )


@cli.command()
@click.option(
    "--format",
    type=click.Choice(["json", "table"], case_sensitive=False),
    default="table",
    help="Specify output format",
)
def accounts(format: str) -> None:
    c = SimpleFINClient(access_url=os.getenv("SIMPLEFIN_ACCESS_URL"))
    accounts = c.get_accounts()

    if format == "json":
        console = Console()
        console.print(json.dumps(accounts, indent=4, cls=DateTimeEncoder))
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


# TODO: Add date range option
@cli.command()
@click.argument("account_id", type=str)
@click.option(
    "lookback_days",
    "--lookback-days",
    type=int,
    default=7,
    help="Number of days to look back for transactions",
)
@click.option(
    "--format",
    type=click.Choice(["json", "table"], case_sensitive=False),
    default="table",
    help="Specify output format",
)
def transactions(account_id: str, format: str, lookback_days: int) -> None:
    c = SimpleFINClient(access_url=os.getenv("SIMPLEFIN_ACCESS_URL"))
    start_dt = dt.date.today() - dt.timedelta(days=lookback_days)
    resp = c.get_transactions(account_id, start_dt)

    console = Console()

    if format == "json":
        console.print(json.dumps(resp, indent=4))
    else:
        if len(resp["accounts"]) == 0:
            console.print("No transactions found")
            return

        table = Table(title=f"Transactions for {account_id}")
        table.add_column("Date")
        table.add_column("Payee")
        table.add_column("Amount")

        for txn in resp["accounts"][0]["transactions"]:
            table.add_row(
                epoch_to_datetime(txn["posted"]).strftime("%d %b %Y"),
                txn["payee"],
                str(txn["amount"]),
            )

        console.print(table)


@cli.command()
def info() -> None:
    c = SimpleFINClient(access_url=os.getenv("SIMPLEFIN_ACCESS_URL"))
    info = c.get_info()
    pprint(info)


if __name__ == "__main__":
    cli()
