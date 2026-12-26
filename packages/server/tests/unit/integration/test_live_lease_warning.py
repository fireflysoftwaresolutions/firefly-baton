"""``io.firefly.baton.claim.lease_warning`` (events.md "Live stream", events beyond the journal): 10 minutes before a
claim's maximum hold, and before a connector claim's own lease end (ADR 0040), the live stream carries one warning to
the readers of the claim's project; the holder finds it with ``member=me``. It holds ids and times only, and is never
journaled."""

import datetime as dt
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.domain.events import HolderNotice
from baton_server.integration.live.components import LeaseWarnings
from baton_server.integration.live.stream import StreamFilter, Subscriber, matches
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.persistence.live import LiveEvent, LiveRow

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000beef")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000b1")
CLAIM = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000c1")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000d1")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
ENDS = NOW + dt.timedelta(minutes=10)


@dataclass(frozen=True)
class Organization:
    slug: str


class Identity:
    async def organization(self, org_id: uuid.UUID) -> Organization:
        return Organization("acme")


class Projects:
    async def keys(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {PROJECT: "acme/eu-fee-launch"} if PROJECT in project_ids else {}


class Writer:
    def __init__(self) -> None:
        self.written: list[LiveEvent] = []

    async def append(self, event: LiveEvent) -> None:
        self.written.append(event)


class Clock:
    async def now(self) -> dt.datetime:
        return NOW


class Provided[T]:
    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


def warnings(writer: Writer) -> LeaseWarnings:
    return LeaseWarnings(writer, Provided(Identity()), Provided(Projects()), Clock())  # type: ignore[arg-type]


def notice(kind: str, project: uuid.UUID | None = PROJECT, member: uuid.UUID | None = ANA) -> HolderNotice:
    return HolderNotice(ORG, SESSION, member, CLAIM, kind, project, ends_at=ENDS)


def reader(member: uuid.UUID) -> Subscriber:
    principal = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member,
        org_role=OrgRole.MEMBER,
    )
    return Subscriber(principal, StreamFilter(type_prefixes=("claim.",), mine_only=True))


@pytest.mark.parametrize(("kind", "warning"), [("max_hold_warning", "max_hold"), ("lease_warning", "lease")])
async def test_a_claim_ending_soon_is_one_live_warning_for_its_projects_readers(kind: str, warning: str) -> None:
    writer = Writer()
    await warnings(writer).on_holder_notice(notice(kind))
    (written,) = writer.written
    assert (written.type, written.audience, written.project_id) == (
        "claim.lease_warning",
        f"project:{PROJECT}",
        PROJECT,
    )
    event = written.event
    assert event["type"] == "io.firefly.baton.claim.lease_warning"
    assert (event["source"], event["subject"], event["time"]) == (
        "/orgs/acme/projects/acme/eu-fee-launch",
        f"claim:{encode('clm', CLAIM)}",
        "2026-12-21T10:00:00.000000Z",
    )
    assert event["id"].startswith("lve_")
    assert (event["batonchain"], event["batonseq"]) == (None, None)
    assert event["data"] == {
        "claim": encode("clm", CLAIM),
        "warning": warning,
        "ends_at": "2026-12-21T10:10:00.000000Z",
        "session": encode("ses", SESSION),
        "attribution": {"member": encode("mbr", ANA)},
        "texts": [],
    }


async def test_a_warning_reaches_the_holder_through_member_me_and_no_one_else() -> None:
    writer = Writer()
    await warnings(writer).on_holder_notice(notice("max_hold_warning"))
    (written,) = writer.written
    row = LiveRow(1, ORG, written.project_id, written.audience, written.type, written.event, NOW)
    assert (matches(reader(ANA), row), matches(reader(BEN), row)) == (True, False)


async def test_a_claim_outside_any_project_warns_only_its_holder() -> None:
    writer = Writer()
    await warnings(writer).on_holder_notice(notice("lease_warning", project=None))
    (written,) = writer.written
    assert (written.audience, written.event["source"]) == (f"member:{ANA}", "/orgs/acme")


@pytest.mark.parametrize("kind", ["granted_from_queue", "claim_lost", "broken", "handoff"])
async def test_other_holder_notices_are_not_lease_warnings(kind: str) -> None:
    writer = Writer()
    await warnings(writer).on_holder_notice(notice(kind))
    assert writer.written == []


async def test_a_warning_with_no_holder_member_and_no_project_has_no_reader_and_is_not_written() -> None:
    writer = Writer()
    await warnings(writer).on_holder_notice(notice("lease_warning", project=None, member=None))
    assert writer.written == []
