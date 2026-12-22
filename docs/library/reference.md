# API reference

Everything below can be imported from the `simplefin` package, for example
`from simplefin import SimpleFINClient`.

::: simplefin.SimpleFINClient

## Models

The client returns these models. Each is a frozen dataclass, built from an
object in a SimpleFIN response, and keeps that object in `raw`.

::: simplefin.Account

::: simplefin.AccountSet

::: simplefin.Organization

::: simplefin.Transaction

::: simplefin.Holding

## Sync

`SimpleFINClient.sync` takes and returns these. `SyncState` is the state you
store between syncs.

::: simplefin.SyncState

::: simplefin.SyncResult

## Exceptions

::: simplefin.SimpleFINError

::: simplefin.ClientNotInitializedError

::: simplefin.InvalidSetupTokenError

::: simplefin.UnexpectedResponseError
