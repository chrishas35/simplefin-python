import os
import time
from collections.abc import Callable, Iterator

import pytest


@pytest.fixture(autouse=True)
def set_time_zone() -> Iterator[Callable[[str], None]]:
    """Pin the local time zone, which dates use, and restore it afterwards.

    Tests run in US Central time unless they call the fixture with another zone.
    """
    original = os.environ.get("TZ")

    def set_zone(name: str) -> None:
        os.environ["TZ"] = name
        time.tzset()

    set_zone("America/Chicago")
    yield set_zone

    if original is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = original
    time.tzset()
