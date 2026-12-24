# Security Policy

## Supported versions

Only the latest release gets security fixes.

## Reporting a vulnerability

Please **don't** open a public issue or pull request for a security problem.
Report it privately through GitHub instead:

1. Go to the [Security tab](https://github.com/chrishas35/simplefin-python/security).
2. Click **Report a vulnerability**.

Please include:

- the version of `simplefin` you're using
- what the problem is and what an attacker could do with it
- steps to reproduce it, or a proof of concept

**Never include a real Access URL or setup token in a report.** Access URLs have
credentials built into them. Use the SimpleFIN Bridge demo Access URL
(`https://demo:demo@beta-bridge.simplefin.org/simplefin`) or a placeholder instead.
If you've exposed a real Access URL, revoke it in your SimpleFIN Bridge account.

This is a spare-time project, so responses are best effort. You'll hear back once your report has been looked at, and you'll be
credited in the advisory unless you'd rather not be.

## Scope

This policy covers the `simplefin` Python library and its command line interface.
Problems with the SimpleFIN protocol or the SimpleFIN Bridge service itself should
go to [SimpleFIN](https://www.simplefin.org/).
