"""The decisions behind retrying a request, kept free of I/O.

The sync client sleeps and sends around these functions. An async client can
share them and only swap `time.sleep` for `asyncio.sleep`.
"""

import datetime as dt
import random
from email.utils import parsedate_to_datetime

import httpx

# Rate limiting (429) and transient server errors. Other 5xx statuses, such as
# 501 Not Implemented, won't succeed on a second try.
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# GETs are idempotent, so a request that failed in transit is safe to repeat
RETRY_EXCEPTIONS = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)

BACKOFF_BASE = 0.5
"""Seconds to wait before the first retry, doubling for each one after it."""

MAX_DELAY = 60.0
"""The longest wait before a retry. A `Retry-After` asking for more means give
up, since retrying sooner would only spend requests the server will refuse."""


def parse_retry_after(value: str | None, now: dt.datetime) -> float | None:
    """Read a `Retry-After` header, as seconds or an HTTP date.

    Returns:
        The seconds to wait, or None if the header is missing or invalid.
    """
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)
    return max(0.0, (when - now).total_seconds())


def retry_delay(
    attempt: int,
    retry_after: float | None = None,
    *,
    rand: float | None = None,
) -> float | None:
    """Return how many seconds to wait before a retry.

    Args:
        attempt: The retry number, starting at 0 for the first retry.
        retry_after: The wait the server asked for, if any.
        rand: A number in [0, 1) for jitter, from `random.random` by default.

    Returns:
        The server's requested wait, or exponential backoff with full jitter
        when it gave none, never more than `MAX_DELAY`. None if the server
        asked for more than `MAX_DELAY`, meaning don't retry.
    """
    if retry_after is not None:
        return retry_after if retry_after <= MAX_DELAY else None
    if rand is None:
        rand = random.random()
    return min(BACKOFF_BASE * 2**attempt, MAX_DELAY) * rand
