from datetime import datetime

import pytest

from badminton import timing


@pytest.fixture(autouse=True)
def registration_clock(monkeypatch):
    
    clock = {"now": datetime(2026, 9, 21, 12, tzinfo=timing.LOCAL_ZONE)}
    monkeypatch.setattr(timing, "now", lambda: clock["now"])
    return clock
