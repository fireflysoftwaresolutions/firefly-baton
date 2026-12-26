"""``baton_who`` reads its sessions' claims a few sessions at a time and stops once the listed sessions alone pass the
answer's ceiling (``listed_bytes``): ``fit_who`` cuts sessions from the end, so the claims of the sessions after that
point never reach the answer. The answer is the same as when every session's claims are read, whatever the sizes."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, cast

from hypothesis import given, settings
from hypothesis import strategies as st

from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.integration.mcp.tools.status import PER_SESSION, STRUCTURED_LIMIT, fit_who, structured_size
from baton_server.knowledge.application.bindings import WHO_BATCH, ContextTeamViewSources
from baton_server.ledger.application.api import LedgerApi
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.knowledge.test_knowledge_bindings import ANA_P, PROJECT, provided


class Sessions:
    """``count`` live sessions; session ``index`` holds ``claims[index]`` claims of ``note[index]`` characters."""

    def __init__(self, claims: Sequence[int], note: Sequence[int]) -> None:
        self.ids = [uuid.UUID(int=index + 1) for index in range(len(claims))]
        self.claims = dict(zip(self.ids, claims, strict=True))
        self.note = dict(zip(self.ids, note, strict=True))
        self.reads: list[list[uuid.UUID]] = []

    async def live_session_rows(
        self, principal: Principal, project_ids: Any, member_ids: Any, *, moment: Any = None
    ) -> Any:
        return [({"id": f"ses_{session.hex}", "branch": "main"}, None, None, session) for session in self.ids]

    async def claims_of_sessions(
        self, principal: Principal, session_ids: Any, *, limit: int | None = None, moment: Any = None
    ) -> Any:
        self.reads.append(list(session_ids))
        return {
            session: [
                {"id": f"clm_{session.hex}_{number}", "note": "§" * self.note[session]}
                for number in range(min(self.claims[session], limit if limit is not None else self.claims[session]))
            ]
            for session in session_ids
        }


def sources(sessions: Sessions) -> ContextTeamViewSources:
    return ContextTeamViewSources(
        provided(cast("ExecutionApi", sessions)),
        provided(cast("CoordinationApi", sessions)),
        provided(cast("LedgerApi", object())),
        provided(cast("HandoffsApi", object())),
    )


async def answer(sessions: Sessions, holders: list[dict[str, Any]], listed_bytes: int | None) -> tuple[str, Any]:
    """What ``baton_who`` answers from these rows: its body after ``fit_who``, and the listing."""
    rows = await sources(sessions).who(
        ANA_P, [PROJECT], None, claims_per_session=PER_SESSION, listed_bytes=listed_bytes
    )
    body: dict[str, Any] = {
        "sessions": [{"session": dict(row["session"]), "claims": list(row["claims"])} for row in rows],
        "path_holders": list(holders),
    }
    listed = fit_who(body)
    return str(sorted(body.items())), (listed.shown, listed.total)


@settings(max_examples=60, deadline=None)
@given(
    layout=st.lists(st.tuples(st.integers(0, 7), st.integers(0, 3000)), min_size=0, max_size=120),
    holders=st.integers(0, 40),
)
async def test_the_answer_is_the_same_as_when_every_sessions_claims_are_read(
    layout: list[tuple[int, int]], holders: int
) -> None:
    claims, note = [count for count, _ in layout], [size for _, size in layout]
    path_holders = [{"claim": f"clm_holder_{index}", "note": "h" * 900} for index in range(holders)]
    every = await answer(Sessions(claims, note), path_holders, None)
    prefix = await answer(Sessions(claims, note), path_holders, STRUCTURED_LIMIT)
    assert prefix == every


async def test_claims_are_read_eight_sessions_at_a_time_and_stop_past_the_ceiling() -> None:
    """301 sessions of 5 claims of about 600 bytes each (the NFR-6 set's shape): the listed sessions pass 64 KiB within
    the first few batches, so the rest of the 301 sessions' claims are never read."""
    sessions = Sessions([5] * 301, [600] * 301)
    await sources(sessions).who(ANA_P, [PROJECT], None, claims_per_session=PER_SESSION, listed_bytes=STRUCTURED_LIMIT)
    assert all(len(read) == WHO_BATCH for read in sessions.reads)
    read = [session for batch in sessions.reads for session in batch]
    assert read == sessions.ids[: len(read)], "in the listing's order, each session once"
    entry = structured_size({"session": {"id": f"ses_{sessions.ids[0].hex}", "branch": "main"}, "claims": []})
    entry += 5 * structured_size({"id": f"clm_{sessions.ids[0].hex}_0", "note": "§" * 600}) + 5
    needed = -(-STRUCTURED_LIMIT // entry)  # sessions whose entries pass the ceiling
    assert len(read) == -(-needed // WHO_BATCH) * WHO_BATCH


async def test_without_a_ceiling_every_sessions_claims_are_read_at_once() -> None:
    sessions = Sessions([5] * 30, [600] * 30)
    await sources(sessions).who(ANA_P, [PROJECT], None, claims_per_session=PER_SESSION)
    assert sessions.reads == [sessions.ids]


async def test_each_session_lists_at_most_its_share_of_claims_when_read_in_batches() -> None:
    """20 sessions of 7 small claims, under the ceiling: each session lists its first 5 claims, never all 7."""
    sessions = Sessions([7] * 20, [10] * 20)
    rows = await sources(sessions).who(
        ANA_P, [PROJECT], None, claims_per_session=PER_SESSION, listed_bytes=STRUCTURED_LIMIT
    )
    assert [len(row["claims"]) for row in rows] == [5] * 20
    assert [claim["id"] for claim in rows[0]["claims"]] == [f"clm_{sessions.ids[0].hex}_{n}" for n in range(5)]
