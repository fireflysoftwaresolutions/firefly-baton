"""Plans and specs (R26): kinds plan, spec, spike, bugfix, adr and doc; versioned bodies with their SHA-256.

States draft, approved and superseded (terminal). Every revision stores the full body, its hash and a reason. An
approval names the version it covers and bumps the plan; a revision that changes the body of an approved plan
returns it to draft and names the version the approval covered, one that keeps the body keeps the approval (R26.4).
Requirement and criterion ids at the start of a heading, as a bullet's bold lead, or as the first cell of a table's
body row become anchors (R26.5, OQ-22, ADR 0056). A doc has versions only: no state, no approval, no anchors (R26.7).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Forbidden, StaleVersion, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version
from baton_server.work.domain.values import UNSET, Unset, bounded_text, require_reason

BODY_LIMIT: Final = 200_000
HEADING_LIMIT: Final = 300
_ID: Final = r"(R\d{1,4}(?:\.\d{1,4})?|AC-\d{1,5})"
_HEADING: Final = re.compile(rf"^ {{0,3}}#{{1,6}}\s+{_ID}(?=[\s:.,)\-]|$)[\s:.\-]*(.*?)\s*#*\s*$")
_BULLET: Final = re.compile(rf"^\s*(?:[-*+]|\d+[.)])\s+\*\*{_ID}\*\*[\s:.\-]*(.*?)\s*$")
_FENCE: Final = re.compile(r"^\s{0,3}(```|~~~)")
_ROW_INDENT: Final = re.compile(r"^ {0,3}[^ \t]")
_PIPE: Final = re.compile(r"(?<!\\)\|")
_DELIMITER_CELL: Final = re.compile(r":?-+:?")
_ROW_ID: Final = re.compile(rf"{_ID}|\*\*{_ID}\*\*")
SETTINGS_REASON_MINIMUM: Final = 10
SETTINGS_REASON_MAXIMUM: Final = 500


class PlanKind(StrEnum):
    PLAN = "plan"
    SPEC = "spec"
    SPIKE = "spike"
    BUGFIX = "bugfix"
    ADR = "adr"
    DOC = "doc"


TEMPLATE_SECTIONS: dict[PlanKind, tuple[str, ...]] = {
    PlanKind.PLAN: (
        "Summary",
        "Context",
        "Goals",
        "Non-goals",
        "Approach",
        "Steps",
        "Verification",
        "Risks",
        "Open questions",
    ),
    PlanKind.SPEC: (
        "Summary",
        "Problem",
        "Who it is for",
        "Requirements",
        "Out of scope",
        "Acceptance criteria",
        "Risks",
        "Open questions",
    ),
    PlanKind.SPIKE: ("Question", "Timebox", "Options", "Method", "Findings", "Recommendation"),
    PlanKind.BUGFIX: (
        "Symptom",
        "How to reproduce",
        "Expected and actual",
        "Root cause",
        "Fix",
        "Verification",
        "Prevention",
    ),
    PlanKind.ADR: ("Context", "Decision", "Options considered", "Consequences"),
    PlanKind.DOC: (),
}
"""Each kind's template sections, in order, as createPlan's description lists them (R26.1). An ADR has no Status
section: the plan's state is its status. A doc has none."""


def template_body(kind: PlanKind) -> str:
    """The body of a plan created without one: each section a level-2 heading and one empty line, and nothing else;
    a doc's is empty."""
    return "".join(f"## {section}\n\n" for section in TEMPLATE_SECTIONS[kind])


class PlanState(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    SUPERSEDED = "superseded"


def body_sha256(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def parse_anchors(body: str) -> dict[str, str | None]:
    """Anchor id → its heading, in order of first appearance, outside fenced code: the text after an id at the start
    of a heading or as a bullet's bold lead, or the next non-empty cell of a table row whose first cell is the id.

    A table is a header row followed at once by a delimiter row of as many cells; neither is an anchor, and the
    table's body rows run to the first line that is not one (ADR 0056 decision 3)."""
    anchors: dict[str, str | None] = {}
    lines = body.splitlines()
    fence: str | None = None
    table = False
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        opened = _FENCE.match(line)
        if opened is not None:
            marker = opened.group(1)
            fence = None if fence == marker else (fence or marker)
            table = False
            continue
        if fence is not None:
            continue
        cells = _cells(line)
        if cells is None:
            table = False
        elif not table:
            delimiter = _cells(lines[index]) if index < len(lines) else None
            if delimiter is not None and len(delimiter) == len(cells) and _is_delimiter(delimiter):
                table, index = True, index + 1
                continue
        found = _row_anchor(cells) if table and cells is not None else _line_anchor(line)
        if found is not None and found[0] not in anchors:
            anchors[found[0]] = found[1][:HEADING_LIMIT] or None
    return anchors


def _line_anchor(line: str) -> tuple[str, str] | None:
    """The id at the start of a heading or as a bullet's bold lead, and the text after it."""
    match = _HEADING.match(line) or _BULLET.match(line)
    return None if match is None else (match.group(1), match.group(2).strip())


def _row_anchor(cells: list[str]) -> tuple[str, str] | None:
    """The id that is a table row's whole first cell, bold or not, and the row's next non-empty cell."""
    match = _ROW_ID.fullmatch(cells[0])
    if match is None:
        return None
    return match.group(1) or match.group(2), next((cell for cell in cells[1:] if cell), "")


def _cells(line: str) -> list[str] | None:
    """A table line's trimmed cells, ``\\|`` read as ``|``; None when the line is indented four spaces or more (or
    by a tab), is a block quote's, or holds no unescaped ``|``."""
    text = line.strip()
    if _ROW_INDENT.match(line) is None or text.startswith(">") or _PIPE.search(text) is None:
        return None
    text = text.removeprefix("|")
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [cell.replace("\\|", "|").strip() for cell in _PIPE.split(text)]


def _is_delimiter(cells: list[str]) -> bool:
    return all(_DELIMITER_CELL.fullmatch(cell) for cell in cells)


@dataclass(slots=True)
class Anchor:
    anchor: str
    heading: str | None
    first_version: int
    last_version: int | None = None

    @property
    def present(self) -> bool:
        return self.last_version is None


@dataclass(frozen=True, slots=True)
class Revision(ValueObject):
    plan_id: uuid.UUID
    version: int
    body: TextField
    sha256: str
    body_changed: bool
    reason: TextField | None
    created_at: dt.datetime
    member_id: uuid.UUID | None
    approval_covered_version: int | None = None
    attribution: Attribution | None = None


@dataclass(slots=True, eq=False)
class Plan(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    human_id: str
    kind: PlanKind
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None
    title: str
    body: TextField
    sha256: str
    created_at: dt.datetime
    updated_at: dt.datetime
    state: PlanState | None = PlanState.DRAFT
    version: int = 1
    path_hint: str | None = None
    approved_version: int | None = None
    approved_by_member_id: uuid.UUID | None = None
    approved_at: dt.datetime | None = None
    superseded_by_plan_id: uuid.UUID | None = None
    last_revised_by_member_id: uuid.UUID | None = None
    """The member of the last revision that changed the body: the body's author, who may not approve it."""
    imported: bool = False
    anchors: dict[str, Anchor] = field(default_factory=dict[str, Anchor])
    owner_member_id: uuid.UUID | None = None
    """The one member who answers for the plan's work (R26.8); none for an ADR or a doc, which hold no work."""
    open_to_take: bool = False
    """People may take its unassigned work at once (R56.1)."""
    default_accountable_member_id: uuid.UUID | None = None
    """The accountable of its steps when they name none; the owner when unset."""
    milestone_id: uuid.UUID | None = None
    settings_version: int = 1
    """The settings' own version: a settings change never touches the body's version or its approval (R26.9)."""

    @property
    def holds_work(self) -> bool:
        """Plans, specs, spikes and bug fixes hold work; ADRs and docs do not (ADR 0044 decision 1)."""
        return self.kind not in (PlanKind.ADR, PlanKind.DOC)

    def require_work(self) -> None:
        if not self.holds_work:
            raise ValidationFailed(
                f"A {self.kind.value} holds no work; only plans, specs, spikes and bug fixes do.",
                errors=[("/plan", "holds no work")],
            )
        self._refuse_if_superseded("add work")

    def change_settings(
        self,
        *,
        based_on: int | None,
        owner: uuid.UUID | Unset | None = UNSET,
        open_to_take: bool | Unset = UNSET,
        default_accountable: uuid.UUID | Unset | None = UNSET,
        milestone: uuid.UUID | Unset | None = UNSET,
        reason: TextField | None = None,
    ) -> list[DomainEvent]:
        """``updatePlanSettings``: its own version (``settings_version``), never the body's or its approval
        (R26.9); a new owner needs a reason of 10 to 500 characters and is journaled apart (``plan.owner_changed``)."""
        if not self.holds_work:
            raise ValidationFailed(
                f"A {self.kind.value} has no settings; only plans, specs, spikes and bug fixes do.",
                errors=[("/plan", "no settings")],
            )
        self._refuse_if_superseded("change settings")
        next_version = require_version(self.settings_version, based_on)
        events: list[DomainEvent] = []
        if isinstance(owner, uuid.UUID) and owner != self.owner_member_id:
            why = require_reason(reason, minimum=SETTINGS_REASON_MINIMUM)
            if len(why.text) > SETTINGS_REASON_MAXIMUM:
                raise ValidationFailed(
                    "A reason has at most 500 characters.", errors=[("/reason", "at most 500 characters")]
                )
            payload = {"from": str(self.owner_member_id) if self.owner_member_id else None, "to": str(owner)}
            events.append(DomainEvent("plan.owner_changed", "plan", self.id, payload, (why,)))
            self.owner_member_id = owner
        changed: dict[str, Any] = {}
        if not isinstance(open_to_take, Unset) and open_to_take != self.open_to_take:
            self.open_to_take = open_to_take
            changed["open_to_take"] = open_to_take
        if not isinstance(default_accountable, Unset) and default_accountable != self.default_accountable_member_id:
            self.default_accountable_member_id = default_accountable
            changed["default_accountable"] = str(default_accountable) if default_accountable else None
        if not isinstance(milestone, Unset) and milestone != self.milestone_id:
            self.milestone_id = milestone
            changed["milestone"] = str(milestone) if milestone else None
        if not events and not changed:
            return []
        self.settings_version = next_version
        names = sorted({*changed, *(["owner"] if events else [])})
        settings = {"settings_version": next_version, "changed": names, **changed}
        texts = (reason,) if reason is not None and not events else ()
        events.append(DomainEvent("plan.settings_changed", "plan", self.id, settings, texts))
        return events

    @classmethod
    def create(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        human_id: str,
        kind: PlanKind | str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        title: str,
        body: TextField,
        reason: TextField | None,
        member_id: uuid.UUID | None,
        now: dt.datetime,
        path_hint: str | None = None,
        imported: bool = False,
        owner_member_id: uuid.UUID | None = None,
        open_to_take: bool = False,
    ) -> tuple[Plan, Revision, list[DomainEvent]]:
        """A plan of kind plan, spec, spike or bug fix has an owner: its creator, or the member for whom an agent
        created it (R26.8); an ADR or a doc has none."""
        chosen = PlanKind(kind)
        if (project_id is None) == (initiative_id is None):
            raise ValidationFailed("A plan belongs to one project or one initiative.", errors=[("/project", "scope")])
        if len(body.text) > BODY_LIMIT:
            raise ValidationFailed("A plan body is at most 200,000 characters.", errors=[("/body", "too long")])
        sha = body_sha256(body.text)
        plan = cls(
            id=id,
            org_id=org_id,
            human_id=human_id,
            kind=chosen,
            project_id=project_id,
            initiative_id=initiative_id,
            title=bounded_text(title, pointer="/title", minimum=1, maximum=200),
            body=body,
            sha256=sha,
            created_at=now,
            updated_at=now,
            state=None if chosen is PlanKind.DOC else PlanState.DRAFT,
            path_hint=bounded_text(path_hint, pointer="/path_hint", minimum=1, maximum=300) if path_hint else None,
            last_revised_by_member_id=member_id,
            imported=imported,
        )
        if plan.holds_work:
            plan.owner_member_id = owner_member_id or member_id
            plan.open_to_take = open_to_take
            if plan.owner_member_id is None:
                raise ValidationFailed("A plan has an owner.", errors=[("/owner", "required")])
        if chosen is not PlanKind.DOC:
            plan.anchors = {anchor: Anchor(anchor, heading, 1) for anchor, heading in parse_anchors(body.text).items()}
        revision = Revision(id, 1, body, sha, True, reason, now, member_id)
        payload = {"human_id": human_id, "kind": chosen.value, "version": 1, "sha256": sha}
        texts = (body, reason) if reason is not None else (body,)
        return plan, revision, [DomainEvent("plan.created", "plan", id, payload, texts)]

    @property
    def present_anchors(self) -> list[Anchor]:
        return [anchor for anchor in self.anchors.values() if anchor.present]

    def _refuse_if_superseded(self, event: str) -> None:
        if self.state is PlanState.SUPERSEDED:
            raise TransitionNotAllowed("plan", self.state.value, event, [])

    def revise(
        self,
        *,
        body: TextField,
        reason: TextField | None,
        title: str | None,
        based_on: int | None,
        member_id: uuid.UUID | None,
        now: dt.datetime,
    ) -> tuple[Revision, list[DomainEvent]]:
        self._refuse_if_superseded("revise")
        why = require_reason(reason, minimum=1)
        next_version = require_version(self.version, based_on)
        if len(body.text) > BODY_LIMIT:
            raise ValidationFailed("A plan body is at most 200,000 characters.", errors=[("/body", "too long")])
        sha = body_sha256(body.text)
        changed = sha != self.sha256
        covered: int | None = None
        if changed and self.state is PlanState.APPROVED:
            covered = self.approved_version
            self.state = PlanState.DRAFT
            self.approved_version = None
            self.approved_by_member_id = None
            self.approved_at = None
        added: list[str] = []
        removed: list[str] = []
        if self.kind is not PlanKind.DOC:
            found = parse_anchors(body.text)
            for anchor in self.present_anchors:
                if anchor.anchor not in found:
                    anchor.last_version = self.version
                    removed.append(anchor.anchor)
            for name, heading in found.items():
                current = self.anchors.get(name)
                if current is None:
                    self.anchors[name] = Anchor(name, heading, next_version)
                    added.append(name)
                elif not current.present:
                    current.last_version = None
                    current.heading = heading
                    added.append(name)
                else:
                    current.heading = heading
        if title is not None:
            self.title = bounded_text(title, pointer="/title", minimum=1, maximum=200)
        self.body = body
        self.sha256 = sha
        self.version = next_version
        self.updated_at = now
        if changed:
            self.last_revised_by_member_id = member_id
        revision = Revision(self.id, next_version, body, sha, changed, why, now, member_id, covered)
        payload: dict[str, Any] = {
            "version": next_version,
            "sha256": sha,
            "body_changed": changed,
            "approval_reset_from": covered,
            "anchors_added": sorted(added),
            "anchors_removed": sorted(removed),
        }
        texts = (body, why) if changed else (why,)
        return revision, [DomainEvent("plan.revised", "plan", self.id, payload, texts)]

    def approve(
        self,
        *,
        version: int,
        approver: uuid.UUID,
        approver_may_approve: bool,
        reason: TextField | None,
        now: dt.datetime,
        approval_id: uuid.UUID | None = None,
    ) -> tuple[Revision, list[DomainEvent]]:
        """Approve the current version; the plan moves to the next version with the same body. A doc has versions
        but no approval (R26.7)."""
        if self.kind is PlanKind.DOC:
            raise TransitionNotAllowed("plan", "doc", "approve", [], detail="A doc has no approval.")
        if self.state is not PlanState.DRAFT:
            state = self.state.value if self.state is not None else "none"
            raise TransitionNotAllowed("plan", state, "approve", ["revise"] if self.state is PlanState.APPROVED else [])
        if version != self.version:
            raise StaleVersion(self.version)
        if approver == self.last_revised_by_member_id:
            raise Forbidden("The member who made the last revision cannot approve it.", slug=ProblemType.SELF_APPROVAL)
        if not approver_may_approve:
            raise Forbidden("The policy does not let this member approve plans of the project.")
        self.state = PlanState.APPROVED
        self.approved_version = version
        self.approved_by_member_id = approver
        self.approved_at = now
        self.version = version + 1
        self.updated_at = now
        revision = Revision(self.id, self.version, self.body, self.sha256, False, reason, now, approver)
        payload = {"version": version, "approval": str(approval_id) if approval_id else None}
        texts = (reason,) if reason is not None else ()
        return revision, [DomainEvent("plan.approved", "plan", self.id, payload, texts)]

    def record_imported_approval(
        self, *, approver: uuid.UUID | None, approval_id: uuid.UUID, now: dt.datetime
    ) -> tuple[Revision, list[DomainEvent]]:
        """The approval devkit recorded for the current version of an imported plan (R32.4): it already happened,
        so the rules a new approval meets (another member than the last reviser, the policy's approvers) were
        devkit's to check; the plan moves to the next version with the same body, as an approval does."""
        if not self.imported or self.kind is PlanKind.DOC or self.state is not PlanState.DRAFT:
            state = self.state.value if self.state is not None else "doc"
            raise TransitionNotAllowed("plan", state, "approve", [])
        version = self.version
        self.state = PlanState.APPROVED
        self.approved_version = version
        self.approved_by_member_id = approver
        self.approved_at = now
        self.version = version + 1
        self.updated_at = now
        revision = Revision(self.id, self.version, self.body, self.sha256, False, None, now, approver)
        payload = {"version": version, "approval": str(approval_id)}
        return revision, [DomainEvent("plan.approved", "plan", self.id, payload)]

    def supersede(
        self,
        *,
        by_plan_id: uuid.UUID,
        reason: TextField,
        moved_items: tuple[uuid.UUID, ...] = (),
        moved_runs: tuple[uuid.UUID, ...] = (),
    ) -> list[DomainEvent]:
        """Superseded is terminal; its open items and its running and blocked runs move to the superseding plan
        (R26.9), which ``plan.superseded`` names."""
        if self.kind is PlanKind.DOC or self.state is PlanState.SUPERSEDED:
            state = self.state.value if self.state is not None else "doc"
            raise TransitionNotAllowed("plan", state, "supersede", [])
        if by_plan_id == self.id:
            raise ValidationFailed("A plan cannot supersede itself.", errors=[("/by", "the same plan")])
        require_reason(reason)
        self.state = PlanState.SUPERSEDED
        self.superseded_by_plan_id = by_plan_id
        payload = {
            "by": str(by_plan_id),
            "moved_items": [str(item) for item in moved_items],
            "moved_runs": [str(run) for run in moved_runs],
        }
        return [DomainEvent("plan.superseded", "plan", self.id, payload, (reason,))]

    def check_body(self, received_sha256: str) -> list[DomainEvent]:
        """A body devkit holds against the recorded hash: drift is a body changed without a revision (R26.6)."""
        if received_sha256 == self.sha256:
            return []
        payload = {"recorded_sha256": self.sha256, "received_sha256": received_sha256}
        return [DomainEvent("plan.body_drift_detected", "plan", self.id, payload)]
