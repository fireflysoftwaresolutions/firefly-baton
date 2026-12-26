"""The names a person confirmation's summary reads its ids by (ADR 0047).

The person approving a request reads its targets by name, never only by id: her desktop and her old laptop, the
service account she lets act as her, the projects it reaches. Each name is read in the confirming member's
organization and only where she may read the record by the rule its own reads follow, so a summary never shows a
name she could not read otherwise:

- members and teams: every member of the organization reads them;
- devices and agents: their own member, admins and auditors (``getDevice``, ``listAgents``);
- tokens: their own member and admins (``listTokens``, ``revokeToken``), named by kind and device;
- delegations: their own member, admins and auditors (``listDelegations``), named by their service account;
- service accounts: every member, as ``createDelegation`` reads the account it names for any member, and every
  record of an agent of the account names it (``AgentRef``);
- away periods: whoever sees the member's dates (``listAwayPeriods``), named by their days;
- the other contexts' records through ``RecordNames``, by their own reads.

An id the member may not read, or that names nothing, is left out and the summary shows the id.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping

from pyfly.container import service

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_server.identity.application.ports import (
    AgentRepository,
    AwayPeriodRepository,
    DelegationRepository,
    DeviceRepository,
    MemberRepository,
    RecordNames,
    ServiceAccountRepository,
    SummaryNames,
    TeamRepository,
    TokenStore,
)
from baton_server.identity.application.work_profiles import WorkProfileService
from baton_server.identity.domain.confirmations import (
    NAMED_KINDS,
    Name,
    away_name,
    delegation_name,
    host_name,
    token_name,
)
from baton_server.shared.kernel.principal import OrgRole, Principal

_OVERSEERS = (OrgRole.ADMIN, OrgRole.AUDITOR)


def _by_kind(ids: Collection[str]) -> dict[str, dict[uuid.UUID, str]]:
    """The ids of a kind the summary names, decoded, by kind: each uuid with the TypeID it was written as."""
    grouped: dict[str, dict[uuid.UUID, str]] = {}
    for value in ids:
        kind = value.rpartition("_")[0]
        if kind not in NAMED_KINDS:
            continue
        try:
            grouped.setdefault(kind, {})[decode(value, kind)] = value
        except InvalidTypeIdError:
            continue
    return grouped


@service
class ConfirmationNames(SummaryNames):
    def __init__(
        self,
        members: MemberRepository,
        devices: DeviceRepository,
        tokens: TokenStore,
        accounts: ServiceAccountRepository,
        delegations: DelegationRepository,
        agents: AgentRepository,
        teams: TeamRepository,
        away: AwayPeriodRepository,
        profiles: WorkProfileService,
        records: RecordNames,
    ) -> None:
        self._members = members
        self._devices = devices
        self._tokens = tokens
        self._accounts = accounts
        self._delegations = delegations
        self._agents = agents
        self._teams = teams
        self._away = away
        self._profiles = profiles
        self._records = records

    async def of(self, principal: Principal, ids: Collection[str]) -> Mapping[str, Name]:
        names: dict[str, Name] = {}
        for kind, wanted in sorted(_by_kind(ids).items()):
            found = await self._of_kind(principal, kind, list(wanted))
            names.update({wanted[record_id]: name for record_id, name in found.items() if record_id in wanted})
        return names

    async def _of_kind(self, principal: Principal, kind: str, ids: list[uuid.UUID]) -> Mapping[uuid.UUID, Name]:
        org_id = principal.org_id
        match kind:
            case "mbr":
                return {member: Name(name) for member, name in (await self._members.display_names(org_id, ids)).items()}
            case "team":
                teams = [await self._teams.get(org_id, team_id) for team_id in ids]
                return {team.id: Name(team.name) for team in teams if team is not None}
            case "sva":
                accounts = await self._accounts.get_many(org_id, ids)
                return {account.id: Name(account.name) for account in accounts.values()}
            case "dev":
                devices = await self._devices.get_many(org_id, ids)
                return {
                    device.id: Name(device.name)
                    for device in devices.values()
                    if self._sees_own(principal, device.member_id)
                }
            case "agt":
                agents = await self._agents.get_many(org_id, ids)
                return {
                    # An agent without a label reads as the program it runs in, an MCP client's own part quoted.
                    agent.id: Name(agent.label) if agent.label else host_name(agent.host_kind)
                    for agent in agents.values()
                    if agent.member_id is not None and self._sees_own(principal, agent.member_id)
                }
            case "tok":
                return await self._token_names(principal, ids)
            case "dlg":
                return await self._delegation_names(principal, ids)
            case "awy":
                return await self._away_names(principal, ids)
            case _ if kind in self._records.kinds:
                return await self._records.names(principal, kind, ids)
            case _:
                return {}

    @staticmethod
    def _sees_own(principal: Principal, member_id: uuid.UUID | None) -> bool:
        """A record of one member that its member, admins and auditors read."""
        return principal.org_role in _OVERSEERS or (member_id is not None and member_id == principal.member_id)

    async def _token_names(self, principal: Principal, ids: list[uuid.UUID]) -> dict[uuid.UUID, Name]:
        tokens = [await self._tokens.get(principal.org_id, token_id) for token_id in ids]
        readable = [
            token
            for token in tokens
            if token is not None
            and (
                principal.org_role is OrgRole.ADMIN
                or (principal.member_id is not None and token.subject_member_id == principal.member_id)
            )
        ]
        devices = await self._devices.get_many(
            principal.org_id, {token.device_id for token in readable if token.device_id is not None}
        )
        names: dict[uuid.UUID, Name] = {}
        for token in readable:
            device = devices.get(token.device_id) if token.device_id is not None else None
            names[token.id] = token_name(token.kind.value, device.name if device is not None else None)
        return names

    async def _delegation_names(self, principal: Principal, ids: list[uuid.UUID]) -> dict[uuid.UUID, Name]:
        delegations = [await self._delegations.get(principal.org_id, delegation_id) for delegation_id in ids]
        readable = [d for d in delegations if d is not None and self._sees_own(principal, d.member_id)]
        accounts = await self._accounts.get_many(principal.org_id, {d.service_account_id for d in readable})
        return {
            delegation.id: delegation_name(accounts[delegation.service_account_id].name)
            for delegation in readable
            if delegation.service_account_id in accounts
        }

    async def _away_names(self, principal: Principal, ids: list[uuid.UUID]) -> dict[uuid.UUID, Name]:
        periods = [period for period in [await self._away.get(principal.org_id, i) for i in ids] if period is not None]
        viewers = await self._profiles.viewers(principal, {period.member_id for period in periods})
        return {
            period.id: away_name(period.starts_on, period.ends_on)
            for period in periods
            if principal.org_role is OrgRole.ADMIN or viewers[period.member_id].sees_dates
        }
