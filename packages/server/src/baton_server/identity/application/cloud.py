"""Cloud sessions on the member's own token (contracts/hooks.md "Cloud sessions"; R38.8, D30, ADR 0041).

v1 has no runner identity: a cloud session (Claude Code on the web, Codex cloud) starts from a hook that presents the
member's connector token, or that says it runs in a cloud. Its session then runs on the member's cloud device for its
host, "cloud · Claude Code on the web", which the member's first cloud start of that host creates and every later
one reuses, and everything it does is reported, never observed: trust ``cloud_reported``.
"""

from __future__ import annotations

import dataclasses

from pyfly.container import service

from baton_server.identity.application.connectors import TOUCH_INTERVAL
from baton_server.identity.application.ports import DeviceRepository
from baton_server.identity.domain.devices import CLOUD_RUNNERS, Device
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal


@service
class CloudDevices:
    def __init__(self, devices: DeviceRepository, journal: Journal, clock: DatabaseClock) -> None:
        self._devices = devices
        self._journal = journal
        self._clock = clock

    async def principal(self, principal: Principal, *, host_kind: str) -> Principal:
        """The caller acting from its member's cloud device of ``host_kind``, with trust ``cloud_reported``: the
        device is created at the member's first cloud start of that host (``device.registered``) and reused after;
        its agent is found again by host kind on that device."""
        member_id = principal.member_id
        if member_id is None:
            raise Forbidden("A cloud session belongs to a person: a service token acting for nobody opens none.")
        runner, _ = CLOUD_RUNNERS.get(host_kind, ("other", ""))
        now = await self._clock.now()
        device = await self._devices.find_cloud(principal.org_id, member_id, runner)
        if device is None:
            device, events = Device.register_cloud(
                org_id=principal.org_id, device_id=uuid7(), member_id=member_id, host_kind=host_kind, now=now
            )
            await self._devices.add(device)
            attribution = dataclasses.replace(
                principal.attribution(), trust=TrustLevel.CLOUD_REPORTED, device_id=device.id, device_label=None
            )
            await self._journal.record(principal.org_id, ChainRef.organization(principal.org_id), events, attribution)
        elif device.last_seen_at is None or now - device.last_seen_at >= TOUCH_INTERVAL:
            await self._devices.touch(principal.org_id, device.id, now)
        return dataclasses.replace(
            principal, trust=TrustLevel.CLOUD_REPORTED, device_id=device.id, device_label=None, agent_id=None
        )
