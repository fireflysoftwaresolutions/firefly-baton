"""Who does what: the one rule for changing the responsible, the accountable, the consulted or the informed of a
work item or a run step (ADR 0044 decisions 4, 5 and 7; R54.1 to R54.8, R46.7, R28.12, R56.1).

Every path calls ``decide``: ``assignItem`` and ``assignStep``, the deprecated assignee fields of ``updateItem``,
``updateStep`` and ``addSteps``, ``delegateItem``, ``reassignStep``, ``takeInboxItem``, a take, a board move between
lanes and a distribution. The rule is pure: the caller reads the unit and resolves every holder the change names
(``Candidate``), and ``decide`` answers the roles after the change (``Assignment``) or refuses it, so no path can be
more permissive than another and one test covers them all.

Who may change what:

- **People who answer for the work** change any role: an admin, a maintainer of the project, the plan's owner, the
  unit's accountable, and for a step its run's owner (R54.4).
- **The responsible** moves their own work to themselves, one of their agents, a team they belong to, or, with a
  reason, a teammate who may work in the project; or hands it back to nobody with a reason (D159).
- **Anyone who sees an item** adds or removes only themselves as informed by watching it (R25.4).
- **A take** makes the taker responsible for unassigned work open to take, or for a team's work when they are in
  the team (R56.1); everything else is a take request, which the decider accepts as someone who answers for it.
- **An accepted handoff** gives its receiver the work it carried, work in progress included (R54.7): the change
  makes the receiver's person responsible and nothing else, needs no reason (the handoff is the record) and keeps an
  item's lock, which the handoff carries.
- **An agent** (a token an agent holds) takes or asks for itself or its person, assigns every role of the steps of
  a run its own session owns (R28.12), moves work between its person and that person's agents, and moves the cards of
  its own set of work (itself, its person, its person's agents, a team of its person, nobody); anything else is 403
  ``person-required`` with how the person makes the change (R46.7, D151). A destructive tool the host confirmed with
  the person, from the person's own chat or Cowork session, counts as the person (ADR 0043).

Replacing a responsible or an accountable needs a reason of 10 to 500 characters, except a take, whose request is
its reason. Work in progress changes hands only by handing it over (R54.7): an item under another member's lock
only by a delegation of a maintainer or an admin (which releases the lock), a step a live session runs never here.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.confirmations import needs_confirmation, person_confirmed
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    PersonRequired,
    RateLimited,
    ValidationFailed,
    WorkInProgress,
)
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Surface
from baton_server.shared.kernel.text import sanitize_inline

REASON_MINIMUM: Final = 10
REASON_MAXIMUM: Final = 500
CONSULTED_LIMIT: Final = 20
INFORMED_LIMIT: Final = 50

DIRECT_HOST: Final = "direct"
"""The host kind of a person's direct record: her console sign-in and her CLI outside an agent (ADR 0017 decision
4). The record keeps every session's attribution, but it is the person herself, not an agent: no agent list answers
it and no role takes it as a holder (D726)."""
PERSON_NOT_AGENT: Final = "That is the person, not an agent: name the member."

# Tokens a person holds: the console session, the device CLI outside an agent session, the one-hour admin token.
_PERSON_TOKEN_KINDS: Final = frozenset({"device", "admin"})
# The OAuth grant of a chat connector at /mcp (claude.ai, Claude Desktop, ChatGPT): the only credential whose
# confirmed tool calls may count as the person (C-BE-36).
_OAUTH_TOKEN_KIND: Final = "oauth"  # noqa: S105 - a token kind, not a secret
_CHAT_SURFACES: Final = frozenset({Surface.CLAUDE_CONNECTORS, Surface.CHATGPT_APP})


class UnitKind(StrEnum):
    ITEM = "item"
    STEP = "step"


class HolderKind(StrEnum):
    PERSON = "person"
    TEAM = "team"
    AGENT = "agent"
    LANE = "lane"


class Via(StrEnum):
    """The path of a change, as the journal's ``via`` names it (events.md ``item.assigned``, ``step.assigned``)."""

    ASSIGN = "assign"
    UPDATE = "update"
    DELEGATE = "delegate"
    TAKE = "take"
    TEAM_TAKE = "team_take"
    BOARD = "board"
    DISTRIBUTION = "distribution"
    HAND_BACK = "hand_back"
    CREW = "crew"
    WATCH = "watch"
    HANDOFF = "handoff"


_TAKES: Final = frozenset({Via.TAKE, Via.TEAM_TAKE})


class Channel(StrEnum):
    """How a call acts: as the person, as an agent, or as the person through a host-confirmed chat tool."""

    PERSON = "person"
    AGENT = "agent"
    CONFIRMED_CHAT = "confirmed_chat"


@dataclass(frozen=True, slots=True)
class Holder:
    """Who holds a role (openapi ``AssigneeRef``, ids only). ``member_id`` is always the person: the person itself,
    or the person of an agent or of a lane's agent; ``None`` for a team, and for an integrating system's agent."""

    kind: HolderKind
    member_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    lane_id: uuid.UUID | None = None

    @classmethod
    def person(cls, member_id: uuid.UUID) -> Holder:
        return cls(HolderKind.PERSON, member_id=member_id)

    @classmethod
    def team(cls, team_id: uuid.UUID) -> Holder:
        return cls(HolderKind.TEAM, team_id=team_id)

    @classmethod
    def agent(cls, agent_id: uuid.UUID, *, person: uuid.UUID | None) -> Holder:
        return cls(HolderKind.AGENT, member_id=person, agent_id=agent_id)

    @classmethod
    def lane(cls, lane_id: uuid.UUID, *, agent: uuid.UUID | None, person: uuid.UUID | None) -> Holder:
        return cls(HolderKind.LANE, member_id=person, agent_id=agent, lane_id=lane_id)

    @property
    def id(self) -> uuid.UUID:
        """The holder's own record: the lane, the agent, the team or the person."""
        own = {
            HolderKind.LANE: self.lane_id,
            HolderKind.AGENT: self.agent_id,
            HolderKind.TEAM: self.team_id,
            HolderKind.PERSON: self.member_id,
        }[self.kind]
        if own is None:
            raise ValueError(f"a {self.kind} holder names its {self.kind}")
        return own

    def entry(self) -> dict[str, str]:
        """``{kind, id}`` of the roles entries (``item.roles_changed``)."""
        return {"kind": self.kind.value, "id": str(self.id)}

    def of_person(self, member_id: uuid.UUID | None) -> bool:
        """The person or one of the person's agents or lanes (never a team)."""
        return member_id is not None and self.kind is not HolderKind.TEAM and self.member_id == member_id


@dataclass(frozen=True, slots=True)
class Candidate:
    """A holder a change names, with the facts the caller read about it.

    ``may_work``: the person (an agent's person) is active and may work in the unit's project. ``capabilities``: an
    agent's (``None`` for a person or a team, which are not checked, R46.2). ``teammate``: the person shares a team
    with the acting person (a responsible's delegation). ``person_ref``: the person's ``MemberRef`` body, for the
    422 ``person`` member and the warning's name. ``open_units`` and ``capacity``: the responsible's open work before
    the change and their capacity (the lower of an agent's and its person's, H4); ``None`` gives no warning.
    ``direct``: the agent is the person's direct record (host kind ``direct``, her console sign-in or her CLI outside
    an agent), which is the person herself and never holds a role (D726).
    """

    holder: Holder
    may_work: bool = True
    capabilities: frozenset[str] | None = None
    teammate: bool = False
    person_ref: Mapping[str, Any] | None = None
    open_units: int | None = None
    capacity: int | None = None
    direct: bool = False


@dataclass(frozen=True, slots=True)
class How:
    """How the person makes a change themself: the console page and the CLI command outside an agent session."""

    console_path: str
    command: str | None = None


@dataclass(frozen=True, slots=True)
class Actor:
    """Who changes the roles, with the rights the caller resolved: the person's organization role, their project
    role on the unit's project and their teams."""

    member_id: uuid.UUID | None
    channel: Channel
    agent_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    org_admin: bool = False
    maintainer: bool = False
    team_ids: frozenset[uuid.UUID] = field(default_factory=frozenset[uuid.UUID])

    @classmethod
    def of(
        cls,
        principal: Principal,
        *,
        maintainer: bool = False,
        team_ids: Iterable[uuid.UUID] = (),
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
    ) -> Actor:
        return cls(
            member_id=principal.member_id,
            channel=channel_of(principal, confirmed_tool=confirmed_tool, session_is_own_chat=session_is_own_chat),
            agent_id=principal.agent_id,
            session_id=principal.session_id,
            org_admin=principal.is_admin(),
            maintainer=maintainer,
            team_ids=frozenset(team_ids),
        )

    @property
    def is_agent(self) -> bool:
        return self.channel is Channel.AGENT


def channel_of(principal: Principal, *, confirmed_tool: bool = False, session_is_own_chat: bool = False) -> Channel:
    """The person's console session, device CLI and admin token act as the person; every other token (a session, a
    connector, a delegated or a service token) is one an agent holds, deny by default (R46.7). A destructive MCP tool
    the host confirms with the person counts as the person only from the person's own chat or Cowork session; from
    any other session it answers 409 ``session-not-eligible`` (ADR 0043, ADR 0044 decision 7), and only through the
    chat connector's OAuth grant (token kind ``oauth``, a chat surface, trust ``mcp_connector``): a device, session
    or header connector token that a caller marks confirmed still answers 409 (C-BE-36). At ``/mcp`` a device
    credential (trust ``mcp_device``) is one an agent holds: it never counts as the person (D169, ADR 0047). On a
    mutating REST request the device token is the person only while a person confirmation of that request is used
    in the open unit (``shared.kernel.confirmations``); reads keep it as the person."""
    if confirmed_tool:
        chat_grant = (
            principal.token_kind == _OAUTH_TOKEN_KIND
            and principal.surface in _CHAT_SURFACES
            and principal.trust is TrustLevel.MCP_CONNECTOR
        )
        if not session_is_own_chat or not chat_grant:
            raise Conflict(
                ProblemType.SESSION_NOT_ELIGIBLE,
                "This tool counts as your own answer only from your own chat or Cowork session.",
            )
        return Channel.CONFIRMED_CHAT
    if principal.kind is PrincipalKind.SERVICE_ACCOUNT or principal.trust is TrustLevel.MCP_DEVICE:
        return Channel.AGENT
    if needs_confirmation(principal) and not person_confirmed(principal):
        return Channel.AGENT
    if principal.console_session_id is not None or principal.token_kind in _PERSON_TOKEN_KINDS:
        return Channel.PERSON
    return Channel.AGENT


@dataclass(frozen=True, slots=True)
class Unit:
    """The item or step as the caller read it.

    ``plan_owner``: the owner of its plan. ``run_owner`` and ``run_session``: a step's run's owner and the session
    that owns the run. ``takeable``: unassigned work that may be taken at once (in no plan, or a plan open to take,
    R56.1). ``lock_holder``: the member of an item's held lock, with its ``HolderSummary`` body. ``running_session``:
    a live session runs the step, with its ``SessionRef`` body. ``how``: the page and command for ``person-required``.
    """

    kind: UnitKind
    how: How
    responsible: Holder | None = None
    accountable: uuid.UUID | None = None
    consulted: frozenset[Holder] = field(default_factory=frozenset[Holder])
    informed: frozenset[Holder] = field(default_factory=frozenset[Holder])
    capability: str | None = None
    plan_owner: uuid.UUID | None = None
    run_owner: uuid.UUID | None = None
    run_session: uuid.UUID | None = None
    takeable: bool = False
    lock_holder: uuid.UUID | None = None
    lock_holder_ref: Mapping[str, Any] | None = None
    running_session: uuid.UUID | None = None
    running_session_ref: Mapping[str, Any] | None = None


class Unchanged:
    """A role the change leaves as it is."""

    _instance: Unchanged | None = None

    def __new__(cls) -> Unchanged:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "UNCHANGED"


UNCHANGED: Final = Unchanged()


@dataclass(frozen=True, slots=True)
class Change:
    """One change of a unit's roles (openapi ``AssignmentChange``): ``responsible`` and ``accountable`` take a
    candidate, ``None`` (nobody) or ``UNCHANGED``."""

    responsible: Candidate | Unchanged | None = UNCHANGED
    accountable: Candidate | Unchanged | None = UNCHANGED
    consulted_add: tuple[Candidate, ...] = ()
    consulted_remove: tuple[Holder, ...] = ()
    informed_add: tuple[Candidate, ...] = ()
    informed_remove: tuple[Holder, ...] = ()
    reason: str | None = None
    via: Via = Via.ASSIGN


@dataclass(frozen=True, slots=True)
class ChangeWarning:
    """A warning that never refuses the change (openapi ``ChangeWarning``)."""

    code: str
    text: str
    open: int | None = None
    capacity: int | None = None

    def body(self) -> dict[str, str]:
        return {"code": self.code, "text": self.text}


@dataclass(frozen=True, slots=True)
class Assignment:
    """The unit's roles after the change, what changed, and what follows from it."""

    kind: UnitKind
    via: Via
    responsible: Holder | None
    accountable: uuid.UUID | None
    consulted: frozenset[Holder]
    informed: frozenset[Holder]
    previous_responsible: Holder | None
    previous_accountable: uuid.UUID | None
    consulted_added: tuple[Holder, ...] = ()
    consulted_removed: tuple[Holder, ...] = ()
    informed_added: tuple[Holder, ...] = ()
    informed_removed: tuple[Holder, ...] = ()
    reason: str | None = None
    release_lock: bool = False
    warnings: tuple[ChangeWarning, ...] = ()

    @property
    def responsible_changed(self) -> bool:
        return self.responsible != self.previous_responsible

    @property
    def accountable_changed(self) -> bool:
        return self.accountable != self.previous_accountable

    @property
    def roles_changed(self) -> bool:
        return self.accountable_changed or any(
            (self.consulted_added, self.consulted_removed, self.informed_added, self.informed_removed)
        )

    @property
    def changed(self) -> bool:
        return self.responsible_changed or self.roles_changed

    def assigned_payload(
        self,
        *,
        version: int | None,
        distribution: uuid.UUID | None = None,
        request: uuid.UUID | None = None,
        handoff: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """``item.assigned`` (with the item's ``version``) or ``step.assigned`` (``version=None``): the new and the
        previous holder, an agent's person in ``*_member`` (R46.5), the path and the distribution or request, and
        for ``via: handoff`` the handoff it came from (ADR 0048)."""
        payload: dict[str, Any] = {} if version is None else {"version": version}
        payload |= _holder_fields("to", self.responsible, lanes=self.kind is UnitKind.STEP)
        payload |= _holder_fields("from", self.previous_responsible, lanes=self.kind is UnitKind.STEP)
        payload["via"] = self.via.value
        payload["distribution"] = _text(distribution)
        payload["request"] = _text(request)
        if handoff is not None and self.via is Via.HANDOFF:
            payload["handoff"] = str(handoff)
        over = next((warning for warning in self.warnings if warning.code == "over_capacity"), None)
        payload["over_capacity"] = {"open": over.open, "capacity": over.capacity} if over is not None else None
        return payload

    def roles_payload(self, *, version: int | None, distribution: uuid.UUID | None = None) -> dict[str, Any] | None:
        """``item.roles_changed`` or ``step.roles_changed``; ``None`` when only the responsible changed."""
        if not self.roles_changed:
            return None
        payload: dict[str, Any] = {} if version is None else {"version": version}
        payload["accountable"] = (
            {"from": _text(self.previous_accountable), "to": _text(self.accountable)}
            if self.accountable_changed
            else None
        )
        payload["consulted_added"] = [holder.entry() for holder in self.consulted_added]
        payload["consulted_removed"] = [holder.entry() for holder in self.consulted_removed]
        payload["informed_added"] = [holder.entry() for holder in self.informed_added]
        payload["informed_removed"] = [holder.entry() for holder in self.informed_removed]
        payload["distribution"] = _text(distribution)
        return payload


def decide(actor: Actor, unit: Unit, change: Change) -> Assignment:
    """The unit's roles after ``change`` by ``actor``, or the refusal: 422 ``validation`` for the shape, 403
    ``person-required`` or ``forbidden`` for the rights, 409 ``work-in-progress``, 422 ``reason-required``, 422
    ``validation`` or ``capability-missing`` for a holder who may not take the role."""
    result = _apply(unit, change)
    if not result.changed:
        return result
    _authorize(actor, unit, change, result)
    _require_free(actor, unit, change, result)
    reason = _reason(actor, change, result)
    _require_eligible(unit, change, result)
    return Assignment(
        kind=result.kind,
        via=result.via,
        responsible=result.responsible,
        accountable=result.accountable,
        consulted=result.consulted,
        informed=result.informed,
        previous_responsible=result.previous_responsible,
        previous_accountable=result.previous_accountable,
        consulted_added=result.consulted_added,
        consulted_removed=result.consulted_removed,
        informed_added=result.informed_added,
        informed_removed=result.informed_removed,
        reason=reason,
        release_lock=_releases_lock(actor, unit, result),
        warnings=_warnings(change, result),
    )


def may_work_on(actor: Actor, responsible: Holder | None) -> bool:
    """Whether the actor's own rights let it change the state, rank or board lane of work held by ``responsible``:
    always for a person (the unit's own transition rules still apply), and for an agent only its own set of work
    (itself, its person, its person's agents, a team of its person, or nobody; R46.7)."""
    return not actor.is_agent or _own_set(actor, responsible)


@dataclass(frozen=True, slots=True)
class WorkLimits:
    """The organization's limits on open take requests per requester in a project (R56.7) and on the units one
    distribution covers (ADR 0044); admins change them (``Organization.work_limits``)."""

    take_requests_per_person: int = 10
    take_requests_per_agent: int = 3
    distribution_units: int = 500

    def __post_init__(self) -> None:
        bounds = (
            ("take_requests_per_person", self.take_requests_per_person, 1, 100),
            ("take_requests_per_agent", self.take_requests_per_agent, 1, 50),
            ("distribution_units", self.distribution_units, 10, 2000),
        )
        errors = [
            (f"/work_limits/{name}", f"between {low} and {high}")
            for name, value, low, high in bounds
            if not low <= value <= high
        ]
        if errors:
            raise ValidationFailed("A work limit is out of its range.", errors=errors)

    def take_requests_for(self, actor: Actor) -> int:
        return self.take_requests_per_agent if actor.is_agent else self.take_requests_per_person


def require_take_limits(
    actor: Actor, *, open_for_unit: Sequence[uuid.UUID], open_in_project: Sequence[uuid.UUID], limits: WorkLimits
) -> None:
    """One open take request per requester and unit, and at most the organization's limit per requester in a project
    (an agent's lower); 429 ``rate-limited`` naming the open requests (R56.7)."""
    if open_for_unit:
        raise RateLimited(
            open_requests=sorted(open_for_unit), detail="You already asked to take this work; that request is open."
        )
    limit = limits.take_requests_for(actor)
    if len(open_in_project) >= limit:
        raise RateLimited(
            open_requests=sorted(open_in_project),
            detail=f"You have {len(open_in_project)} open take requests in this project, the most allowed is {limit}.",
        )


# The change applied, before any check


def _apply(unit: Unit, change: Change) -> Assignment:
    _require_shape(unit, change)
    responsible = unit.responsible
    if not isinstance(change.responsible, Unchanged):
        responsible = change.responsible.holder if change.responsible is not None else None
    accountable = unit.accountable
    if not isinstance(change.accountable, Unchanged):
        accountable = change.accountable.holder.member_id if change.accountable is not None else None
    consulted_added = _sorted({c.holder for c in change.consulted_add} - unit.consulted)
    consulted_removed = _sorted(set(change.consulted_remove) & unit.consulted - set(consulted_added))
    informed_added = _sorted({c.holder for c in change.informed_add} - unit.informed)
    informed_removed = _sorted(set(change.informed_remove) & unit.informed - set(informed_added))
    consulted = (unit.consulted - set(consulted_removed)) | set(consulted_added)
    informed = (unit.informed - set(informed_removed)) | set(informed_added)
    if len(consulted) > CONSULTED_LIMIT:
        raise ValidationFailed(
            f"At most {CONSULTED_LIMIT} are consulted.", errors=[("/consulted_add", f"at most {CONSULTED_LIMIT}")]
        )
    if len(informed) > INFORMED_LIMIT:
        raise ValidationFailed(
            f"At most {INFORMED_LIMIT} are informed.", errors=[("/informed_add", f"at most {INFORMED_LIMIT}")]
        )
    return Assignment(
        kind=unit.kind,
        via=change.via,
        responsible=responsible,
        accountable=accountable,
        consulted=frozenset(consulted),
        informed=frozenset(informed),
        previous_responsible=unit.responsible,
        previous_accountable=unit.accountable,
        consulted_added=consulted_added,
        consulted_removed=consulted_removed,
        informed_added=informed_added,
        informed_removed=informed_removed,
    )


def _require_shape(unit: Unit, change: Change) -> None:
    responsible = change.responsible
    if isinstance(responsible, Candidate) and responsible.holder.kind is HolderKind.LANE and unit.kind is UnitKind.ITEM:
        raise ValidationFailed("A lane is responsible only for a step.", errors=[("/responsible/lane", "steps only")])
    accountable = change.accountable
    if accountable is None and unit.kind is UnitKind.STEP:
        raise ValidationFailed(
            "A step always has one accountable person.", errors=[("/accountable", "one person, never null")]
        )
    if isinstance(accountable, Candidate) and accountable.holder.kind is not HolderKind.PERSON:
        raise ValidationFailed("The accountable is one person.", errors=[("/accountable", "one person")])
    for pointer, candidates in (("/consulted_add", change.consulted_add), ("/informed_add", change.informed_add)):
        if any(candidate.holder.kind is HolderKind.LANE for candidate in candidates):
            raise ValidationFailed("Lanes are never consulted or informed.", errors=[(pointer, "no lanes")])
    _refuse_direct(change)


def _refuse_direct(change: Change) -> None:
    """A person's direct record holds no role on any path, a take included: 422 on its agent field, which names the
    member to write instead (D726)."""
    named: list[tuple[str, Candidate]] = []
    for pointer, candidate in (("/responsible", change.responsible), ("/accountable", change.accountable)):
        if isinstance(candidate, Candidate):
            named.append((pointer, candidate))
    for pointer, candidates in (("/consulted_add", change.consulted_add), ("/informed_add", change.informed_add)):
        named.extend((f"{pointer}/{index}", candidate) for index, candidate in enumerate(candidates))
    for pointer, candidate in named:
        if candidate.direct:
            raise ValidationFailed(PERSON_NOT_AGENT, errors=[(f"{pointer}/agent", "the person, not an agent")])


# Rights


def _authorize(actor: Actor, unit: Unit, change: Change, result: Assignment) -> None:
    if change.via is Via.HANDOFF:
        _authorize_handoff(actor, change, result)
    elif actor.is_agent:
        _authorize_agent(actor, unit, change, result)
    else:
        _authorize_person(actor, unit, change, result)


def _authorize_handoff(actor: Actor, change: Change, result: Assignment) -> None:
    """The receiver of an accepted handoff (or an agent accepting for its person) becomes responsible: nothing else."""
    target, member = change.responsible, actor.member_id
    receives = member is not None and isinstance(target, Candidate) and target.holder == Holder.person(member)
    if not receives or result.roles_changed:
        raise Forbidden("An accepted handoff gives its receiver the work it carried, and nothing else.")


def _authorize_person(actor: Actor, unit: Unit, change: Change, result: Assignment) -> None:
    if change.via in _TAKES and _takes_for(actor, unit, change, result, for_itself=False):
        return
    if _answers_for(actor, unit):
        return
    if change.via is Via.WATCH and _watches_only_self(actor, result):
        return
    if _owns(actor, unit) and not result.roles_changed and _responsible_may_move_to(actor, change):
        return
    raise Forbidden(
        "Only the plan's owner, the accountable, the run's owner of a step, a maintainer or an admin changes this; "
        "the responsible moves their own work to themselves, their agents, a team they belong to or a teammate.",
    )


def _authorize_agent(actor: Actor, unit: Unit, change: Change, result: Assignment) -> None:
    if unit.kind is UnitKind.STEP and unit.run_session is not None and unit.run_session == actor.session_id:
        return
    if change.via in _TAKES:
        allowed = _takes_for(actor, unit, change, result, for_itself=True)
    elif change.via is Via.WATCH:
        allowed = _watches_only_self(actor, result)
    else:
        allowed = not result.roles_changed and _agent_moves(actor, change.via, result)
    if allowed:
        return
    raise PersonRequired(
        "An agent changes only its own runs and its person's own work; your person makes this change.",
        console_path=unit.how.console_path,
        command=unit.how.command,
    )


def _answers_for(actor: Actor, unit: Unit) -> bool:
    person = actor.member_id
    if actor.org_admin or actor.maintainer:
        return True
    if person is None:
        return False
    return person in (unit.plan_owner, unit.accountable) or (unit.kind is UnitKind.STEP and unit.run_owner == person)


def _owns(actor: Actor, unit: Unit) -> bool:
    """The actor's person is the responsible (directly or through one of their agents or lanes) or holds the lock."""
    responsible = unit.responsible
    own_responsible = responsible is not None and responsible.of_person(actor.member_id)
    return own_responsible or (actor.member_id is not None and unit.lock_holder == actor.member_id)


def _responsible_may_move_to(actor: Actor, change: Change) -> bool:
    target = change.responsible
    if isinstance(target, Unchanged) or target is None:
        return True
    holder = target.holder
    if holder.kind is HolderKind.TEAM:
        return holder.team_id in actor.team_ids
    if holder.of_person(actor.member_id):
        return True
    return holder.kind is HolderKind.PERSON and target.teammate


def _watches_only_self(actor: Actor, result: Assignment) -> bool:
    if result.responsible_changed or result.accountable_changed or result.consulted_added or result.consulted_removed:
        return False
    selves = {Holder.person(actor.member_id)} if actor.member_id is not None else set[Holder]()
    if actor.is_agent and actor.agent_id is not None:
        selves.add(Holder.agent(actor.agent_id, person=actor.member_id))
    return set(result.informed_added) | set(result.informed_removed) <= selves


def _takes_for(actor: Actor, unit: Unit, change: Change, result: Assignment, *, for_itself: bool) -> bool:
    """A take at once (R56.1): the taker becomes responsible for unassigned work open to take, or for the work of
    a team the taker's person belongs to; an agent takes for itself or its person, a person for themselves."""
    if result.roles_changed or not isinstance(change.responsible, Candidate):
        return False
    takers = {Holder.person(actor.member_id)} if actor.member_id is not None else set[Holder]()
    if for_itself and actor.agent_id is not None:
        takers.add(Holder.agent(actor.agent_id, person=actor.member_id))
    if change.responsible.holder not in takers:
        return False
    current = unit.responsible
    if change.via is Via.TEAM_TAKE:
        return current is not None and current.kind is HolderKind.TEAM and current.team_id in actor.team_ids
    return current is None and unit.takeable


def _agent_moves(actor: Actor, via: Via, result: Assignment) -> bool:
    """Work moved between the agent's person and that person's agents; on the board, the cards of its own set."""
    if via is Via.BOARD:
        return _own_set(actor, result.previous_responsible) and _own_set(actor, result.responsible)
    before, after = result.previous_responsible, result.responsible
    return (
        before is not None
        and after is not None
        and before.of_person(actor.member_id)
        and after.of_person(actor.member_id)
    )


def _own_set(actor: Actor, holder: Holder | None) -> bool:
    if holder is None:
        return True
    if holder.kind is HolderKind.TEAM:
        return holder.team_id in actor.team_ids
    return holder.of_person(actor.member_id)


# Work in progress, reasons, eligibility


def _require_free(actor: Actor, unit: Unit, change: Change, result: Assignment) -> None:
    if not result.responsible_changed or change.via is Via.HANDOFF:
        return  # handing over is how work in progress changes hands (R54.7)
    if unit.kind is UnitKind.STEP and unit.running_session is not None:
        raise WorkInProgress(
            "A live session runs this step: a handoff of its run, or the step going unverified, moves it.",
            session=unit.running_session_ref,
        )
    held_by_other = unit.lock_holder is not None and unit.lock_holder != actor.member_id
    delegated = change.via is Via.DELEGATE and not actor.is_agent and (actor.maintainer or actor.org_admin)
    if unit.kind is UnitKind.ITEM and held_by_other and not delegated:
        raise WorkInProgress(
            "Another member holds this item's lock: the holder or a maintainer delegates it.",
            holder=unit.lock_holder_ref,
        )


def _replaces_responsible(actor: Actor, change: Change, result: Assignment) -> bool:
    """Whether the change takes the work from someone: not a take (its request is the reason), not a move between a
    person and their own agents, and not the responsible moving their work to a team they belong to (R54.4)."""
    before, after = result.previous_responsible, result.responsible
    if not result.responsible_changed or before is None or change.via in _TAKES or change.via is Via.HANDOFF:
        return False
    if after is not None and before.member_id is not None and after.of_person(before.member_id):
        return False
    own_to_team = after is not None and after.kind is HolderKind.TEAM and after.team_id in actor.team_ids
    return not (own_to_team and before.of_person(actor.member_id))


def _reason(actor: Actor, change: Change, result: Assignment) -> str | None:
    replaces_responsible = _replaces_responsible(actor, change, result)
    replaces_accountable = result.accountable_changed and result.previous_accountable is not None
    reason = change.reason.strip() if change.reason is not None else None
    if reason is not None and len(reason) > REASON_MAXIMUM:
        raise ValidationFailed(
            f"A reason has at most {REASON_MAXIMUM} characters.", errors=[("/reason", f"at most {REASON_MAXIMUM}")]
        )
    if (replaces_responsible or replaces_accountable) and (reason is None or len(reason) < REASON_MINIMUM):
        who = "responsible" if replaces_responsible else "accountable"
        raise ValidationFailed(
            f"Replacing the {who} needs a reason of {REASON_MINIMUM} to {REASON_MAXIMUM} characters.",
            errors=[("/reason", f"{REASON_MINIMUM} to {REASON_MAXIMUM} characters")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return reason or None


def _require_eligible(unit: Unit, change: Change, result: Assignment) -> None:
    candidates: list[tuple[str, Candidate]] = []
    if isinstance(change.responsible, Candidate) and result.responsible_changed:
        candidates.append(("/responsible", change.responsible))
    if isinstance(change.accountable, Candidate) and result.accountable_changed:
        candidates.append(("/accountable", change.accountable))
    for pointer, candidate in candidates:
        holder = candidate.holder
        if holder.kind is HolderKind.TEAM:
            continue
        require_may_work(pointer, candidate)
        missing = (
            holder.kind is HolderKind.AGENT
            and unit.capability is not None
            and candidate.capabilities is not None
            and unit.capability not in candidate.capabilities
        )
        if missing:
            lacking = ValidationFailed(
                f"This agent does not list the capability {unit.capability}.",
                errors=[(pointer, "capability missing")],
                slug=ProblemType.CAPABILITY_MISSING,
            )
            lacking.extensions["capability"] = unit.capability
            raise lacking


def require_may_work(pointer: str, candidate: Candidate) -> None:
    """422 ``validation`` naming the person when the candidate may not work in the project: a former member, an
    agent whose person may not, or a viewer of the project, who is never responsible nor accountable (ADR 0048).
    ``decide`` checks every new responsible and accountable with it, and a plan's owner and default accountable,
    who answer for the plan's work, are checked the same way."""
    if candidate.may_work:
        return
    agent = candidate.holder.kind in (HolderKind.AGENT, HolderKind.LANE)
    whose = "The agent's person" if agent else "This person"
    error = ValidationFailed(f"{whose} may not work in this project.", errors=[(pointer, "may not work here")])
    if candidate.person_ref is not None:
        error.extensions["person"] = dict(candidate.person_ref)
    raise error


def _releases_lock(actor: Actor, unit: Unit, result: Assignment) -> bool:
    """An item's lock goes when its work changes hands: the holder hands it on or back, or a maintainer delegates
    it (R24.5, R54.7); moving it between the holder and the holder's own agents keeps it."""
    if unit.kind is not UnitKind.ITEM or unit.lock_holder is None or not result.responsible_changed:
        return False
    if result.via is Via.HANDOFF:
        return False  # the handoff carries the lock to its receiver
    after = result.responsible
    return not (after is not None and after.of_person(unit.lock_holder))


def _warnings(change: Change, result: Assignment) -> tuple[ChangeWarning, ...]:
    candidate = change.responsible
    if not isinstance(candidate, Candidate) or not result.responsible_changed:
        return ()
    if candidate.open_units is None or candidate.capacity is None or candidate.open_units + 1 <= candidate.capacity:
        return ()
    count = candidate.open_units + 1
    name = candidate.person_ref.get("display_name") if candidate.person_ref is not None else None
    who = sanitize_inline(str(name), 100) if name else "The responsible"
    return (ChangeWarning("over_capacity", f"{who} has {count} of {candidate.capacity}.", count, candidate.capacity),)


def _holder_fields(prefix: str, holder: Holder | None, *, lanes: bool) -> dict[str, str | None]:
    fields: dict[str, str | None] = {
        f"{prefix}_member": _text(holder.member_id) if holder is not None else None,
        f"{prefix}_team": _text(holder.team_id) if holder is not None else None,
        f"{prefix}_agent": _text(holder.agent_id) if holder is not None else None,
    }
    if lanes:
        fields[f"{prefix}_lane"] = _text(holder.lane_id) if holder is not None else None
    return fields


def _sorted(holders: Iterable[Holder]) -> tuple[Holder, ...]:
    return tuple(sorted(holders, key=lambda holder: (holder.kind.value, str(holder.id))))


def _text(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


__all__ = [
    "CONSULTED_LIMIT",
    "DIRECT_HOST",
    "INFORMED_LIMIT",
    "PERSON_NOT_AGENT",
    "REASON_MAXIMUM",
    "REASON_MINIMUM",
    "UNCHANGED",
    "Actor",
    "Assignment",
    "Candidate",
    "Change",
    "ChangeWarning",
    "Channel",
    "Holder",
    "HolderKind",
    "How",
    "Unchanged",
    "Unit",
    "UnitKind",
    "Via",
    "WorkLimits",
    "channel_of",
    "decide",
    "may_work_on",
    "require_may_work",
    "require_take_limits",
]
