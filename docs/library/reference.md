# API reference

Everything below can be imported from the `simplefin` package, for example
`from simplefin import SimpleFINClient`.

::: simplefin.SimpleFINClient

## Models

The client returns these models. Each is a frozen dataclass, built from an
object in a SimpleFIN response, and keeps that object in `raw`.

::: simplefin.Account

::: simplefin.AccountSet

::: simplefin.Connection

::: simplefin.Organization

::: simplefin.ResponseError

::: simplefin.Transaction

::: simplefin.Holding

## Exceptions

::: simplefin.SimpleFINError

::: simplefin.ClientNotInitializedError

::: simplefin.InvalidSetupTokenError

::: simplefin.UnexpectedResponseError
