import datetime as dt
import json
import os

# from datetime import date
import click
from rich.console import Console
from rich.table import Table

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
@click.option("--pending", is_flag=True, help="Include pending transactions")
def transactions(
    account_id: str, format: str, lookback_days: int, pending: bool
) -> None:
    c = SimpleFINClient(access_url=os.getenv("SIMPLEFIN_ACCESS_URL"))
    start_dt = dt.date.today() - dt.timedelta(days=lookback_days)
    resp = c.get_transactions(account_id, start_dt, pending=pending)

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
            posted = txn["posted"]
            date = (
                "Pending"
                if txn.get("pending") is True or posted == 0
                else epoch_to_datetime(posted).strftime("%d %b %Y")
            )
            table.add_row(
                date, txn.get("payee") or txn["description"], str(txn["amount"])
            )

        console.print(table)


@cli.command()
@click.option(
    "--format",
    type=click.Choice(["json", "table"], case_sensitive=False),
    default="table",
    help="Specify output format",
)
def info(format: str) -> None:
    c = SimpleFINClient(access_url=os.getenv("SIMPLEFIN_ACCESS_URL"))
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
