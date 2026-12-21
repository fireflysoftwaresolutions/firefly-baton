"""A fixed database clock for unit tests (the DatabaseClock port)."""

import datetime as dt

START = dt.datetime(2026, 12, 21, 10, 0, 0, tzinfo=dt.UTC)


class FixedClock:
    def __init__(self, start: dt.datetime = START) -> None:
        self.current = start

    async def now(self) -> dt.datetime:
        return self.current

    async def decision_time(self) -> dt.datetime:
        return self.current

    def advance(self, **delta: float) -> dt.datetime:
        self.current += dt.timedelta(**delta)
        return self.current
