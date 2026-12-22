import logging

import griffe
import pytest


def test_docstrings_have_no_griffe_warnings(caplog: pytest.LogCaptureFixture) -> None:
    # The docs build parses docstrings with griffe, which logs problems such as
    # an Args entry for a missing parameter instead of failing. Parse them the
    # way mkdocstrings does (see zensical.toml) and fail on any warning.
    package = griffe.load("simplefin", docstring_parser="google")
    with caplog.at_level(logging.WARNING, logger="griffe"):
        for obj in _walk(package):
            if obj.docstring:
                obj.docstring.parse("google")

    assert [record.getMessage() for record in caplog.records] == []


def _walk(obj: griffe.Object | griffe.Alias) -> list[griffe.Object | griffe.Alias]:
    # Re-exports are aliases of objects defined, and so walked, elsewhere
    found = [obj]
    for member in obj.members.values():
        if not member.is_alias:
            found.extend(_walk(member))
    return found
