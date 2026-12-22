# Errors and exit codes

Errors print a one-line message to stderr, and the command exits with one of
these codes:

| Code | Meaning |
| ---- | ------- |
| 0 | Success |
| 1 | Error, such as a missing or invalid access URL |
| 2 | Invalid command line usage |
| 3 | The setup token or access URL was rejected |
| 4 | Could not reach the SimpleFIN server |
| 5 | The SimpleFIN server returned an error or invalid response |

`simplefin --help` lists them too.

## Problems SimpleFIN reports

When SimpleFIN reports a problem, such as a connection that needs
re-authenticating, `accounts` and `transactions` print it to stderr as a
warning after their output, since that account's data may be missing or out of
date. Standard output stays clean for JSON and CSV. In Python, the client logs
each problem as a warning and keeps the latest ones in `SimpleFINClient.errors`
(see the [library guide](../library/guide.md#problems-simplefin-reports)).
