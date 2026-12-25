"""The live stream's beans: the journal observer that writes each entry's live event, the replica's LISTEN fan-out
(ADR 0007), the per-event resolution of names and texts, and the presence digest every 30 seconds.

The observer and the fan-out resolve identity, the portfolio and the journal lazily: the journal calls the observer
from inside every context's transaction, so resolving them at construction would be a cycle.

A stream ends when the process is asked to stop (Ctrl+C, SIGTERM; ``GracefulShutdown`` runs the hub's stop), not
when the application shuts down: the server waits for every open answer before it shuts the application down, and a
stream never ends on its own, so a reader's open stream would hold the stop for the whole graceful-shutdown timeout.
The LISTEN connection's readiness (``ListenReadiness``) fails while it, or another worker's of the replica, has been
down for more than 5 seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any, Final, cast

from pyfly.actuator import HealthStatus, ProbeGroup
from pyfly.container import Provider, bean, component, configuration, service
from pyfly.context import post_construct, pre_destroy
from pyfly.context.events import app_event_listener
from pyfly.core import Config
from pyfly.data.transaction import TransactionTemplate
from pyfly.logging import get_logger
from pyfly.scheduling import scheduled

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_server.coordination.domain.events import HolderNotice
from baton_server.execution.application.ports import IdentityGateway, ProjectResolver, SessionFilter, SessionRepository
from baton_server.identity.domain.events import MemberDeactivated, MemberDeactivatedWithoutHandoff
from baton_server.integration.live.stream import (
    LEASE_WARNINGS,
    TYPE_PREFIX,
    LiveSource,
    StreamHub,
    audience_of,
    cloud_event,
    lease_warning_event,
)
from baton_server.journal.application.api import Entry, EntryObserver, Journal
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import frame
from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
from baton_server.shared.observability.worker_health import WorkerHealthFile
from baton_server.shared.persistence.live import LiveEvent, LiveEventRepository, LiveEventWriter, LiveRow
from baton_server.shared.persistence.live_source import RECONNECTED, PostgresLiveSource
from baton_server.shared.web.shutdown import GracefulShutdown

FAN_OUT = "live-fan-out"
CHANNELS = ("baton_live", "baton_token_revoked", "baton_console_session_ended")
LISTEN_GRACE_SECONDS: Final = 5.0
"""ADR 0037: readiness fails while the LISTEN connection has been down for more than 5 seconds."""
POLL_SECONDS: Final = 1.0
"""How often the hub reads ``live_events`` while the LISTEN connection is down."""
TEXT_LIMIT = 2000
_log = get_logger(__name__)


@configuration
class LiveSourceConfiguration:
    @bean
    def live_source(self, config: Config, events: LiveEventRepository) -> LiveSource:
        """The replica's dedicated LISTEN connection on the configured PostgreSQL URL."""
        return PostgresLiveSource(str(config.get("pyfly.data.relational.url")), events)


@component
class JournalLiveObserver(EntryObserver):
    """One live event per journal entry, written as the last statements of the appending transaction."""

    def __init__(
        self, writer: LiveEventWriter, identity: Provider[IdentityGateway], projects: Provider[ProjectResolver]
    ) -> None:
        self._writer = writer
        self._identity = identity
        self._projects = projects

    async def observe(self, entries: Sequence[Entry]) -> None:
        for org_id in sorted({entry.org_id for entry in entries}):
            batch = [entry for entry in entries if entry.org_id == org_id]
            slug = (await self._identity.get().organization(org_id)).slug
            projects = {entry.project_id for entry in batch if entry.project_id is not None}
            keys = await self._projects.get().keys(org_id, projects) if projects else {}
            for entry in batch:
                source = f"/orgs/{slug}"
                if entry.project_id is not None and entry.project_id in keys:
                    source += f"/projects/{keys[entry.project_id]}"
                await self._writer.append(
                    LiveEvent(
                        entry.org_id,
                        entry.project_id,
                        audience_of(entry),
                        entry.type,
                        cloud_event(entry, source=source),
                    )
                )


def _decoded(value: object, prefix: str) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return decode(value, prefix)
    except InvalidTypeIdError:
        return None


def _member_ref(member: uuid.UUID, names: Mapping[uuid.UUID, Any]) -> dict[str, Any]:
    """A ``MemberRef``; a member the read did not find (erased, merged or left) reads as ``former member``."""
    summary = names.get(member)
    return {
        "id": encode("mbr", member),
        "display_name": summary.display_name if summary is not None else "former member",
        "former": summary.former if summary is not None else True,
    }


@component
class LiveResolver:
    """Each event once per batch: its attribution with the names readers see, and the free texts it carries
    (events.md "Live stream"); the stored event holds ids only."""

    def __init__(self, identity: Provider[IdentityGateway], journal: Provider[Journal]) -> None:
        self._identity = identity
        self._journal = journal

    async def __call__(self, org_id: uuid.UUID, rows: Sequence[LiveRow]) -> Mapping[int, Mapping[str, Any]]:
        with bind_transaction_settings(TransactionSettings.system(org_id, FAN_OUT)):
            async with TransactionTemplate().transaction(read_only=True):
                return await self._resolve(org_id, rows)

    async def _resolve(self, org_id: uuid.UUID, rows: Sequence[LiveRow]) -> dict[int, Mapping[str, Any]]:
        attributions = [self._attribution(row) for row in rows]
        members = {_decoded(a.get("member"), "mbr") for a in attributions} - {None}
        agents = {_decoded(a.get("agent"), "agt") for a in attributions} - {None}
        devices = {_decoded(a.get("device"), "dev") for a in attributions} - {None}
        text_ids = {_decoded(t.get("text"), "txt") for row in rows for t in self._texts(row)} - {None}
        identity = self._identity.get()
        found_agents = await identity.agents(org_id, cast("set[uuid.UUID]", agents)) if agents else {}
        persons = {a.member_id for a in found_agents.values() if a.member_id is not None}
        systems = {a.service_account_id for a in found_agents.values() if a.service_account_id is not None}
        wanted = cast("set[uuid.UUID]", members) | persons
        names = await identity.members(org_id, wanted) if wanted else {}
        accounts = await identity.service_account_names(org_id, systems) if systems else {}
        found_devices = await identity.devices(org_id, cast("set[uuid.UUID]", devices)) if devices else {}
        bodies = await self._journal.get().texts(org_id, sorted(cast("set[uuid.UUID]", text_ids))) if text_ids else {}
        resolved: dict[int, Mapping[str, Any]] = {}
        for row, attribution in zip(rows, attributions, strict=True):
            people = dict(attribution)
            member = _decoded(attribution.get("member"), "mbr")
            if member is not None:
                people["member"] = _member_ref(member, names)
            agent = _decoded(attribution.get("agent"), "agt")
            if agent is not None and agent in found_agents:
                found = found_agents[agent]
                system = found.service_account_id
                people["agent"] = {
                    "id": encode("agt", agent),
                    "host_kind": found.host_kind,
                    "label": found.label,
                    "member": _member_ref(found.member_id, names) if found.member_id is not None else None,
                    "service_account": (
                        {"id": encode("sva", system), "name": accounts.get(system, "")} if system is not None else None
                    ),
                }
            device = _decoded(attribution.get("device"), "dev")
            if device is not None and device in found_devices:
                found = found_devices[device]
                people["device"] = {
                    "id": encode("dev", device),
                    "name": found.name,
                    "kind": found.kind.value,
                    "platform": found.platform,
                }
            texts: list[dict[str, Any]] = []
            for reference in self._texts(row):
                text_id = _decoded(reference.get("text"), "txt")
                view = bodies.get(text_id) if text_id is not None else None
                if view is None or view.erased or view.body is None:
                    continue
                author = names.get(view.author_member_id) if view.author_member_id is not None else None
                author_name = author.display_name if author is not None else "unknown"
                texts.append(
                    {"field": view.field, "text": view.body, "framed": frame(view.body, author_name, None, TEXT_LIMIT)}
                )
            data = dict(cast("Mapping[str, Any]", row.event.get("data") or {}))
            data["attribution"] = people
            data["texts"] = texts
            resolved[row.id] = {**row.event, "data": data}
        return resolved

    @staticmethod
    def _attribution(row: LiveRow) -> Mapping[str, Any]:
        data = row.event.get("data")
        found = cast("Mapping[str, Any]", data).get("attribution") if isinstance(data, Mapping) else None
        return cast("Mapping[str, Any]", found) if isinstance(found, Mapping) else {}

    @staticmethod
    def _texts(row: LiveRow) -> list[Mapping[str, Any]]:
        data = row.event.get("data")
        found = cast("Mapping[str, Any]", data).get("texts") if isinstance(data, Mapping) else None
        return (
            [cast("Mapping[str, Any]", t) for t in cast("list[object]", found) if isinstance(t, Mapping)]
            if isinstance(found, list)
            else []
        )


@component
class LiveFanOut:
    """The replica's hub and its LISTEN loop, started with the application and stopped before it closes."""

    def __init__(
        self,
        source: LiveSource,
        projects: Provider[ProjectResolver],
        resolver: LiveResolver,
        shutdown: GracefulShutdown | None = None,
    ) -> None:
        self._source = source
        self._projects = projects
        self.hub = StreamHub(source, self._visible, resolver)
        self._task: asyncio.Task[None] | None = None
        if shutdown is not None:
            shutdown.on_stop(self.hub.stop)

    async def _visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        with bind_transaction_settings(TransactionSettings.for_principal(principal, FAN_OUT)):
            async with TransactionTemplate().transaction(read_only=True):
                return await self._projects.get().visible(principal)

    @post_construct
    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="baton-live-fan-out")

    @pre_destroy
    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self.hub.stop()

    async def _run(self) -> None:
        async for channel, payload in self._source.listen(CHANNELS):
            try:
                await self.handle(channel, payload)
            except Exception:
                _log.exception("live fan-out failed", channel=channel)

    @scheduled(fixed_delay=timedelta(seconds=POLL_SECONDS))
    async def poll(self) -> int:
        """While the LISTEN connection is down, the readers still get every event in order, a second late at most
        (ADR 0037); it reads nothing while the connection listens."""
        try:
            return await self.hub.poll_once()
        except Exception:
            _log.exception("live poll failed")
            return 0

    async def handle(self, channel: str, payload: str) -> int:
        if (channel, payload) == RECONNECTED:
            return await self.hub.catch_up()
        if channel == "baton_live":
            return await self.hub.wake(payload)
        return await self.hub.revoked(channel, payload)

    @app_event_listener
    async def on_member_deactivated(self, fact: MemberDeactivated) -> None:
        self.hub.close_member(fact.org_id, fact.member_id)

    @app_event_listener
    async def on_member_deactivated_without_handoff(self, fact: MemberDeactivatedWithoutHandoff) -> None:
        """Deactivated again after a restore with no successor: their streams close as at any deactivation."""
        self.hub.close_member(fact.org_id, fact.member_id)


@component
class ListenReadiness:
    """Readiness of the replica's LISTEN connections (ADR 0037): DOWN while one has been down for more than 5 seconds,
    with how long; a connection that comes back within them leaves readiness up.

    Each worker of a replica holds its own LISTEN connection, and a probe reaches one worker. So that the probe answers
    for the replica, each worker writes how long its connection has been down to its health file, and this check reads
    the other workers' files as well as its own connection (:class:`WorkerHealthFile`): one worker without its
    connection fails readiness from every worker, until it listens again or its supervisor replaces it."""

    probe_groups = frozenset({ProbeGroup.READINESS})

    def __init__(self, source: LiveSource, workers: WorkerHealthFile) -> None:
        self._source = source
        self._workers = workers
        workers.watch_listen(source.down_for)

    async def health(self) -> HealthStatus:
        down = self._source.down_for()
        if down is not None and down > LISTEN_GRACE_SECONDS:
            return HealthStatus("DOWN", {"reason": "the LISTEN connection is down", "down_seconds": round(down, 1)})
        now = time.monotonic()
        elsewhere = [
            seconds
            for record in self._workers.others(now)
            if (seconds := record.listen_down_at(now)) is not None and seconds > LISTEN_GRACE_SECONDS
        ]
        if elsewhere:
            return HealthStatus(
                "DOWN",
                {
                    "reason": "the LISTEN connection of another worker of the replica is down",
                    "down_seconds": round(max(elsewhere), 1),
                    "workers": len(elsewhere),
                },
            )
        return HealthStatus("UP")


@service
class PresenceDigests:
    """``io.firefly.baton.presence.digest`` every 30 seconds per project with live sessions, for the organizations
    with an open stream on this replica (events.md "Live stream")."""

    def __init__(
        self,
        fan_out: LiveFanOut,
        sessions: SessionRepository,
        writer: LiveEventWriter,
        identity: Provider[IdentityGateway],
        projects: Provider[ProjectResolver],
    ) -> None:
        self._fan_out = fan_out
        self._sessions = sessions
        self._writer = writer
        self._identity = identity
        self._projects = projects

    @scheduled(fixed_delay=timedelta(seconds=30))
    async def publish(self) -> int:
        written = 0
        for org_id in sorted(self._fan_out.hub.organizations()):
            with bind_transaction_settings(TransactionSettings.system(org_id, "presence-digest")):
                async with TransactionTemplate().transaction():
                    written += await self._digest(org_id)
        return written

    async def _digest(self, org_id: uuid.UUID) -> int:
        live = (await self._sessions.list(org_id, SessionFilter(), PageRequest.of(500, None))).items
        projects: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for session in live:
            if session.project_id is not None:
                projects.setdefault(session.project_id, []).append(
                    {
                        "id": encode("ses", session.id),
                        "state": session.state.value,
                        "last_seen_at": format_time(session.last_seen_at),
                        "branch": session.branch,
                        "turn_started_at": format_time(session.turn_started_at) if session.turn_started_at else None,
                    }
                )
        if not projects:
            return 0
        slug = (await self._identity.get().organization(org_id)).slug
        keys = await self._projects.get().keys(org_id, projects.keys())
        for project_id, sessions in sorted(projects.items()):
            event = {
                "specversion": "1.0",
                "id": encode("lve", uuid7()),
                "source": f"/orgs/{slug}/projects/{keys.get(project_id, encode('prj', project_id))}",
                "type": TYPE_PREFIX + "presence.digest",
                "datacontenttype": "application/json",
                "data": {"sessions": sessions},
            }
            await self._writer.append(LiveEvent(org_id, project_id, f"project:{project_id}", "presence.digest", event))
        return len(projects)


@service
class LeaseWarnings:
    """``io.firefly.baton.claim.lease_warning`` (events.md "Live stream"): coordination's warning 10 minutes before a
    claim's maximum hold, or before a connector claim's own lease end (ADR 0040), becomes one live event in the
    warning job's unit, for the readers of the claim's project; a claim outside any project warns its holder only."""

    def __init__(
        self,
        writer: LiveEventWriter,
        identity: Provider[IdentityGateway],
        projects: Provider[ProjectResolver],
        clock: DatabaseClock,
    ) -> None:
        self._writer = writer
        self._identity = identity
        self._projects = projects
        self._clock = clock

    @app_event_listener
    async def on_holder_notice(self, fact: HolderNotice) -> None:
        warning = LEASE_WARNINGS.get(fact.kind)
        if warning is None:
            return
        if fact.project_id is not None:
            audience = f"project:{fact.project_id}"
        elif fact.member_id is not None:
            audience = f"member:{fact.member_id}"
        else:
            return  # a service account's claim outside any project has no reader to warn
        source = f"/orgs/{(await self._identity.get().organization(fact.org_id)).slug}"
        if fact.project_id is not None:
            keys = await self._projects.get().keys(fact.org_id, [fact.project_id])
            source += f"/projects/{keys.get(fact.project_id, encode('prj', fact.project_id))}"
        event = lease_warning_event(
            source=source,
            now=await self._clock.now(),
            claim_id=fact.claim_id,
            warning=warning,
            ends_at=fact.ends_at,
            session_id=fact.session_id,
            member_id=fact.member_id,
        )
        await self._writer.append(LiveEvent(fact.org_id, fact.project_id, audience, "claim.lease_warning", event))
