# Contributing

Thanks for helping with `simplefin`. This guide covers setting up a
development environment, the checks CI runs, the docs, and how pull requests
become releases. To report a security vulnerability, follow
[SECURITY.md](.github/SECURITY.md) instead of opening an issue.

## Setting up

You need [uv](https://docs.astral.sh/uv/). It installs the Python version in
`.python-version` and the project's dependencies:

```
git clone https://github.com/chrishas35/simplefin-python.git
cd simplefin-python
uv sync
```

`simplefin` supports Python 3.13 and later. CI tests each version listed in
the `Programming Language :: Python` classifiers in `pyproject.toml`, the next
Python pre-release (allowed to fail), and the oldest supported version on
Windows and macOS.

To try the CLI without a SimpleFIN Bridge account, use the demo bridge's
Access URL:

```
export SIMPLEFIN_ACCESS_URL=https://demo:demo@beta-bridge.simplefin.org/simplefin
uv run simplefin accounts
```

If you use [direnv](https://direnv.net/), copy `.envrc.dist` to `.envrc` and
`.env.dist` to `.env` to sync the environment and set the demo Access URL
whenever you enter the directory.

## Running the checks

CI runs these on every pull request:

```
uv run pytest          # tests, with coverage, and docstring warnings
uv run ruff format     # format the code (CI runs it with --check)
uv run ruff check      # lint
uv run ty check        # type check
uv run typos           # spelling, in the code and the docs
```

If `typos` flags a word that's spelled correctly, such as a name, allow it in
a `_typos.toml` file (see the
[typos docs](https://github.com/crate-ci/typos/blob/master/docs/reference.md)).

Coverage must stay at 100%. CI combines coverage from every Python version and
operating system it tests, so a branch that only runs on one platform still
counts. Locally, `pytest` checks the same floor for your platform alone.

Tests don't make network requests: they use the saved responses in
`tests/fixtures`, served by
[pytest-httpx](https://colin-b.github.io/pytest_httpx/).

## Docs examples

The CLI examples in `docs/cli/*.md` are generated with
[cog](https://cog.readthedocs.io/). Each example runs the CLI against a saved
demo bridge response in `docs/_examples/demo-responses`, so the output only
changes when the code or the saved responses do. After changing the CLI's
output, regenerate the examples:

```
uv run cog -r -I docs/_examples docs/cli/*.md
```

CI fails if they are out of date (`cog --check`).

To refresh the saved responses with the demo bridge's current data, then
regenerate the examples:

```
uv run python docs/_examples/examples.py refresh
uv run cog -r -I docs/_examples docs/cli/*.md
```

A weekly workflow compares the shape of the saved responses, and of the test
fixtures, with the live demo bridge. Run the same check with:

```
uv run python docs/_examples/examples.py check
```

## Docs site

The docs site is built with [Zensical](https://zensical.org/) from `docs/`,
configured in `zensical.toml`. To preview it locally at
<http://localhost:8000>, rebuilding as you edit:

```
uv run --group docs zensical serve
```

CI builds the site in strict mode, which fails on warnings such as links to
missing pages or anchors. To run the same build:

```
uv run --group docs zensical build --strict
```

Links to other sites are checked every week with
[lychee](https://lychee.cli.rs/), and on pull requests that change Markdown
files. The settings are in `lychee.toml`.

Pull requests from this repository get a preview of the site on Cloudflare
Workers, linked from the pull request as the `docs-preview` deployment. It's
deleted when the pull request closes. Pull requests from forks are built but
not previewed. Merging to `main` publishes the site to GitHub Pages.

The [API reference](https://chrishas35.github.io/simplefin-python/library/reference/)
is generated from the docstrings in `src/simplefin` by
[mkdocstrings](https://mkdocstrings.github.io/python/). Write docstrings in
[Google style](https://mkdocstrings.github.io/griffe/reference/docstrings/#google-style),
with `Args`, `Returns` and `Raises` sections where they help. The docs build
doesn't fail on docstring problems, such as an `Args` entry for a parameter that
doesn't exist, so `tests/test_docstrings.py` parses every docstring with
[griffe](https://mkdocstrings.github.io/griffe/) and fails on any warning.

## Pull requests

Every pull request needs a label that puts it in a release-notes section, and
the Check Release Notes Label check fails until it has one:

| Label | Release notes section |
| --- | --- |
| `breaking` | Breaking Changes (also listed under its type) |
| `enhancement` | Features |
| `bug`, `refactoring` | Fixes & Refactoring |
| `documentation` | Documentation |
| `build` | Build System & CI/CD |
| `dependencies` | Dependency Updates |
| `skip-changelog` | Left out of the release notes |

The Autolabeler adds some labels from the branch name or the changed files
(see `.github/labeler.yml`):

- `feat/` branches get `enhancement`, and `fix/` or `bugfix/` branches get
  `bug`.
- `docs/` branches, or changes only to Markdown files, get `documentation`.
- `ci/`, `build/` and `test/` branches, or changes only to build files such as
  workflows, `tests/`, `pyproject.toml` and `uv.lock`, get `build`.
- `deps/` and Renovate branches get `dependencies`.

A pull request that changes `src/` on a branch without one of these prefixes
gets no label automatically, so a maintainer adds `enhancement` or `bug`.

## Releases

[Release Drafter](https://github.com/release-drafter/release-drafter) keeps
a draft GitHub release up to date as pull requests merge. It sorts them into
sections by label and picks the next version from the labels too. Features
and breaking changes bump the minor version while `simplefin` is below 1.0,
and everything else bumps the patch version. A `minor` label bumps the minor
version without adding a section, for example when a pull request raises a
dependency's minimum version.

Each push to `main` builds a development version, numbered after the next
release (for example `0.5.0.dev3`), and publishes it to
[TestPyPI](https://test.pypi.org/p/simplefin).

To release, a maintainer reviews the draft and publishes it. That creates the
version tag, which builds the packages, publishes them to
[PyPI](https://pypi.org/p/simplefin) with trusted publishing, and attaches
them to the GitHub release.
