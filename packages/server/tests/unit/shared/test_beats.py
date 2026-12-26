"""The replica's renewal throttle that REST calls with a session token and MCP tool calls share (D358): a session is
due a beat once every 15 seconds, and the throttle forgets the sessions whose last beat is older than that."""

import uuid

from baton_server.shared.web.beats import BEAT_EVERY_SECONDS, BeatThrottle

SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e5e1")
OTHER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e5e2")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_throttle_forgets_sessions_whose_beat_is_older_than_fifteen_seconds() -> None:
    clock = Clock()
    throttle = BeatThrottle(clock=clock)
    assert [throttle.due(SESSION), throttle.due(SESSION)] == [True, False]
    clock.now += BEAT_EVERY_SECONDS
    assert throttle.due(OTHER)
    assert throttle.tracked() == 1  # the session's mark went as the other session beat 15 s later
    assert throttle.due(SESSION)
