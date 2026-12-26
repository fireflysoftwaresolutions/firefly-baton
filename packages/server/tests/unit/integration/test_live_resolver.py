"""The live stream names the person of every agent it shows (R46.5): ``AgentRef.member`` and the integrating system of
a service account's agent (R46.6), read in the same batch as the event's own members."""

import datetime as dt
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from baton_protocol.ids import encode
from baton_server.identity.domain.devices import Agent
from baton_server.integration.live.components import LiveResolver
from baton_server.shared.persistence.live import LiveRow

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000beef")
CODER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000c1")
BOT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000c2")
FORGE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000f0")
START = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


@dataclass(frozen=True)
class Summary:
    id: uuid.UUID
    display_name: str
    former: bool = False


class Identity:
    def __init__(self) -> None:
        self.asked_members: set[uuid.UUID] = set()
        self.agents_by_id = {
            CODER: Agent(org_id=ORG, id=CODER, host_kind="claude-code", label="", created_at=START, member_id=BEN),
            BOT: Agent(
                org_id=ORG, id=BOT, host_kind="forge", label="nightly", created_at=START, service_account_id=FORGE
            ),
        }

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Summary]:
        self.asked_members |= set(member_ids)
        names = {ANA: Summary(ANA, "Ana Ruiz"), BEN: Summary(BEN, "Ben Ortiz")}
        return {member: names[member] for member in member_ids if member in names}

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Agent]:
        return {agent: self.agents_by_id[agent] for agent in agent_ids if agent in self.agents_by_id}

    async def devices(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Any]:
        return {}

    async def service_account_names(
        self, org_id: uuid.UUID, account_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str]:
        return {FORGE: "Forge CI"} if FORGE in account_ids else {}


class Journal:
    async def texts(self, org_id: uuid.UUID, text_ids: list[uuid.UUID]) -> Mapping[uuid.UUID, Any]:
        return {}


class Holder:
    def __init__(self, value: object) -> None:
        self.value = value

    def get(self) -> object:
        return self.value


def row(live_id: int, attribution: Mapping[str, str]) -> LiveRow:
    return LiveRow(live_id, ORG, None, "org", "claim.granted", {"data": {"attribution": dict(attribution)}}, START)


async def test_an_agent_is_shown_with_its_person_read_in_the_same_batch() -> None:
    identity = Identity()
    resolver = LiveResolver(Holder(identity), Holder(Journal()))  # type: ignore[arg-type]

    resolved = await resolver._resolve(ORG, [row(1, {"member": encode("mbr", ANA), "agent": encode("agt", CODER)})])

    agent = resolved[1]["data"]["attribution"]["agent"]
    assert agent == {
        "id": encode("agt", CODER),
        "host_kind": "claude-code",
        "label": "",
        "member": {"id": encode("mbr", BEN), "display_name": "Ben Ortiz", "former": False},
        "service_account": None,
    }
    assert identity.asked_members == {ANA, BEN}


async def test_a_service_accounts_agent_names_the_integrating_system_and_no_person() -> None:
    resolver = LiveResolver(Holder(Identity()), Holder(Journal()))  # type: ignore[arg-type]

    resolved = await resolver._resolve(ORG, [row(2, {"agent": encode("agt", BOT)})])

    agent = resolved[2]["data"]["attribution"]["agent"]
    assert agent["member"] is None
    assert agent["service_account"] == {"id": encode("sva", FORGE), "name": "Forge CI"}


async def test_an_agent_whose_person_left_reads_as_a_former_member() -> None:
    identity = Identity()
    identity.agents_by_id[CODER] = Agent(
        org_id=ORG, id=CODER, host_kind="codex", label="", created_at=START, member_id=uuid.UUID(int=77)
    )
    resolver = LiveResolver(Holder(identity), Holder(Journal()))  # type: ignore[arg-type]

    resolved = await resolver._resolve(ORG, [row(3, {"agent": encode("agt", CODER)})])

    person = resolved[3]["data"]["attribution"]["agent"]["member"]
    assert person == {"id": encode("mbr", uuid.UUID(int=77)), "display_name": "former member", "former": True}
