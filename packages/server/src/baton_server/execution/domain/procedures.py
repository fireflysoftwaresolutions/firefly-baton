"""Playbook procedures as a run follows them (ADR 0034): the steps a pinned version plans, what a step still needs to
start or to close, its outcomes and the transition each outcome takes.

A playbook is a procedure for any kind of work (a market study, a document review, a data analysis, a code change).
Its document was validated when it was published (registry), so this module reads it as the meta schema shapes it.
Every predicate is decided from stored data only, by fixed rules, in the playbook's order (ADR 0034 decision 2,
ADR 0035): no expressions, no scripts, no language model.
"""

from __future__ import annotations

import datetime as dt
import math
import re
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, cast

from pyfly.domain import ValueObject

from baton_protocol.ids import encode, is_typeid
from baton_server.execution.domain.work import (
    DONE_OUTCOME,
    END,
    Performer,
    ProgressRun,
    Step,
    StepState,
)
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.ids import uuid7

APPROVED_OUTCOME: Final = "approved"
REQUESTER: Final = "requester"
LEAD: Final = "lead"
STEP_CLOSED: Final = "step_closed"
INPUT_PRESENT: Final = "input_present"
RESULTS_PRESENT: Final = "results_present"
RESULTS_VALID: Final = "results_valid"
CHECKS_PASSED: Final = "checks_passed"
APPROVALS_GIVEN: Final = "approvals_given"
NO_OPEN_CLAIMS: Final = "no_open_claims"
FINDINGS_CITED: Final = "findings_cited"
CRITERION: Final = "criterion"
# Result states that do not count toward what a step must produce.
_NOT_COUNTED: Final = frozenset({"superseded", "rejected", "failed"})


def _texts(values: Any) -> tuple[str, ...]:
    return tuple(str(value) for value in cast("list[Any]", values)) if isinstance(values, list) else ()


def _frozen(value: Any) -> Any:
    """A JSON value as a hashable one: a list becomes a tuple."""
    return tuple(cast("list[Any]", value)) if isinstance(value, list) else value


def _thawed(value: Any) -> Any:
    return list(cast("tuple[Any, ...]", value)) if isinstance(value, tuple) else value


@dataclass(frozen=True, slots=True)
class Criterion(ValueObject):
    """One predicate of the closed set, with the fields its type uses; ``statement`` as the playbook states it."""

    type: str
    statement: tuple[tuple[str, Any], ...]

    @classmethod
    def of(cls, value: Mapping[str, Any]) -> Criterion:
        items = tuple((str(key), _frozen(item)) for key, item in sorted(value.items()))
        return cls(str(value["type"]), items)

    def get(self, key: str, default: Any = None) -> Any:
        return next((value for name, value in self.statement if name == key), default)

    def body(self) -> dict[str, Any]:
        return {key: _thawed(value) for key, value in self.statement}


@dataclass(frozen=True, slots=True)
class RequiredResult(ValueObject):
    kind: str
    min: int
    max: int | None = None


@dataclass(frozen=True, slots=True)
class RequiredCheck(ValueObject):
    kind: str
    on: str | None = None
    min: int = 1


@dataclass(frozen=True, slots=True)
class RequiredApproval(ValueObject):
    count: int
    role: str


@dataclass(frozen=True, slots=True)
class TemplateRequirements(ValueObject):
    """What the template of the item a run serves requires of the work (R41.3): checks by kind, approvals by role and
    done-when criteria, which join the playbook's steps where they can hold (``Procedure.joined``, D760)."""

    checks: tuple[RequiredCheck, ...] = ()
    approvals: tuple[RequiredApproval, ...] = ()
    done_when: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.checks or self.approvals or self.done_when)


def _union_checks(own: Sequence[RequiredCheck], joined: Iterable[RequiredCheck]) -> tuple[RequiredCheck, ...]:
    """The playbook's checks, each raised to the template's minimum for the same kind and result kind, then the
    template's others: a playbook adds requirements, never removes them (ADR 0034 decision 4)."""
    merged = {(check.kind, check.on): check for check in own}
    for check in joined:
        found = merged.get((check.kind, check.on))
        merged[(check.kind, check.on)] = check if found is None else replace(found, min=max(found.min, check.min))
    return tuple(merged.values())


def _union_approvals(
    own: Sequence[RequiredApproval], joined: Iterable[RequiredApproval]
) -> tuple[RequiredApproval, ...]:
    merged = {approval.role: approval for approval in own}
    for approval in joined:
        found = merged.get(approval.role)
        merged[approval.role] = approval if found is None else replace(found, count=max(found.count, approval.count))
    return tuple(merged.values())


def _union_criteria(own: Sequence[Criterion], done_when: Iterable[str]) -> tuple[Criterion, ...]:
    """The playbook's exit criteria, then each done-when criterion of the template it does not state already, as a
    ``criterion`` a person checks."""
    stated = {str(criterion.get("text")) for criterion in own if criterion.type == CRITERION}
    added = [Criterion.of({"type": CRITERION, "text": text}) for text in dict.fromkeys(done_when) if text not in stated]
    return (*own, *added)


@dataclass(frozen=True, slots=True)
class InputDefinition(ValueObject):
    name: str
    label: str
    value_kind: str
    required: bool


@dataclass(frozen=True, slots=True)
class StepDefinition(ValueObject):
    """A playbook step (meta schema ``step``)."""

    key: str
    name: str
    performer: Performer
    kind_of_work: str | None = None
    optional: bool = False
    many: bool = False
    from_template: bool = False
    entry: tuple[Criterion, ...] = ()
    inputs: tuple[str, ...] = ()
    results: tuple[RequiredResult, ...] = ()
    checks: tuple[RequiredCheck, ...] = ()
    approvals: tuple[RequiredApproval, ...] = ()
    exit: tuple[Criterion, ...] = ()
    outcomes: tuple[str, ...] = (DONE_OUTCOME,)
    transitions: tuple[tuple[str, str], ...] = ()

    @classmethod
    def of(cls, value: Mapping[str, Any]) -> StepDefinition:
        performer = cast("Mapping[str, Any]", value.get("performer") or {})
        inputs = _texts(value.get("inputs", []))
        return cls(
            key=str(value["key"]),
            name=str(value["name"]),
            performer=Performer(role=performer.get("role"), capability=performer.get("capability")),
            kind_of_work=value.get("kind_of_work"),
            optional=value.get("optional") is True,
            many=value.get("instances") == "many",
            from_template=value.get("from_template") is True,
            entry=tuple(Criterion.of(item) for item in value.get("entry_criteria", [])),
            inputs=inputs,
            results=tuple(
                RequiredResult(str(item["kind"]), int(item["min"]), item.get("max"))
                for item in value.get("results", [])
            ),
            checks=tuple(
                RequiredCheck(str(item["kind"]), item.get("on"), int(item.get("min", 1))) for item in value["checks"]
            ),
            approvals=tuple(
                RequiredApproval(int(item["count"]), str(item["role"])) for item in value.get("approvals", [])
            ),
            exit=tuple(Criterion.of(item) for item in value.get("exit_criteria", [])),
            outcomes=_texts(value.get("outcomes")) or (DONE_OUTCOME,),
            transitions=tuple((str(item["on"]), str(item["to"])) for item in value.get("transitions", [])),
        )

    @property
    def forward(self) -> str:
        """The outcome that moves the work on: the first the step declares. Only it passes the exit gate; the others
        (``changes_requested``) send the work back without it."""
        return self.outcomes[0]

    @property
    def approved(self) -> str:
        """The outcome the last approval closes the step with: ``approved`` when declared, else the forward one."""
        return APPROVED_OUTCOME if APPROVED_OUTCOME in self.outcomes else self.forward

    @property
    def rejected(self) -> str | None:
        """The outcome a rejection closes the step with: the first other than the approved one; None leaves it
        running (ADR 0043 decision 9)."""
        return next((outcome for outcome in self.outcomes if outcome not in (self.approved, DONE_OUTCOME)), None)

    def target(self, outcome: str) -> str | None:
        """The step key, or ``end``, the outcome's transition leads to; None without one."""
        return next((to for on, to in self.transitions if on == outcome), None)

    @property
    def ends(self) -> bool:
        """One of its outcomes leads to ``end``: the step that finishes the work."""
        return any(to == END for _, to in self.transitions)

    def joined(self, template: TemplateRequirements, required_kinds: Collection[str]) -> StepDefinition:
        """The step with the template's requirements that can hold on it (D760): a check on a result kind when the
        step requires results of that kind; when it leads to ``end``, a check without a kind or on a kind no step of
        the procedure requires (``required_kinds``), the approvals and the done-when criteria; every one of them
        with ``from_template``."""
        produces = {result.kind for result in self.results}
        if self.from_template:
            checks, approvals, done_when = template.checks, template.approvals, template.done_when
        else:
            checks = tuple(
                check
                for check in template.checks
                if (check.on is not None and check.on in produces)
                or (self.ends and (check.on is None or check.on not in required_kinds))
            )
            approvals = template.approvals if self.ends else ()
            done_when = template.done_when if self.ends else ()
        if not (checks or approvals or done_when):
            return self
        return replace(
            self,
            checks=_union_checks(self.checks, checks),
            approvals=_union_approvals(self.approvals, approvals),
            exit=_union_criteria(self.exit, done_when),
        )


@dataclass(frozen=True, slots=True)
class Procedure(ValueObject):
    """A pinned playbook version: its reference, digest, item type, inputs, start step and steps."""

    ref: str
    digest: str
    item_type: str | None
    start: str
    inputs: tuple[InputDefinition, ...]
    steps: tuple[StepDefinition, ...]
    name: str = ""
    title: str = ""

    @classmethod
    def of(cls, ref: str, digest: str, document: Mapping[str, Any]) -> Procedure:
        inputs = tuple(
            InputDefinition(str(item["name"]), str(item["label"]), str(item["value_kind"]), item["required"] is True)
            for item in document.get("inputs", [])
        )
        return cls(
            ref=ref,
            digest=digest,
            item_type=document.get("item_type"),
            start=str(document["start"]),
            inputs=inputs,
            steps=tuple(StepDefinition.of(item) for item in document["steps"]),
            name=str(document.get("name", "")),
            title=str(document.get("title", "")),
        )

    def step(self, key: str | None) -> StepDefinition | None:
        return next((step for step in self.steps if step.key == key), None)

    def joined(self, template: TemplateRequirements) -> Procedure:
        """Each step's effective requirements: the union of the playbook step's and those of the item template that
        can hold on it (ADR 0034 decision 4, D760); the version itself without template requirements."""
        if not template:
            return self
        required = {result.kind for step in self.steps for result in step.results}
        return replace(self, steps=tuple(step.joined(template, required) for step in self.steps))

    def plan(self, *, skip: Collection[str] = ()) -> list[Step]:
        """The run's steps in the playbook's order, one per playbook step (the first instance of a ``many`` step),
        each depending on the earlier steps its ``step_closed`` entry criteria name: the same structure for every
        run of the version (ADR 0035); only the ids are new. A key in ``skip`` must name an optional step."""
        keys = {step.key for step in self.steps}
        for index, key in enumerate(skip):
            definition = self.step(key)
            if key not in keys or definition is None or not definition.optional:
                raise ValidationFailed(
                    "Only an optional step is skipped at the start.", errors=[(f"/skip/{index}", key)]
                )
        numbers: dict[str, int] = {}
        planned: list[Step] = []
        for number, definition in enumerate(self.steps, start=1):
            depends = sorted(
                {
                    numbers[str(criterion.get("step"))]
                    for criterion in definition.entry
                    if criterion.type == STEP_CLOSED and criterion.get("step") in numbers
                }
            )
            planned.append(
                Step(
                    id=uuid7(),
                    number=0,
                    name=definition.name,
                    kind_of_work=definition.kind_of_work,
                    depends_on=tuple(depends),
                    definition_key=definition.key,
                    instance=1 if definition.many else None,
                    performer=definition.performer,
                    optional=definition.optional,
                )
            )
            numbers[definition.key] = number
        return planned


# -- what a step needs ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ResultFact(ValueObject):
    id: uuid.UUID
    kind: str
    state: str


@dataclass(frozen=True, slots=True)
class CheckFact(ValueObject):
    id: uuid.UUID
    kind: str
    result_id: uuid.UUID
    passed: bool
    independent: bool


@dataclass(frozen=True, slots=True)
class StepFacts(ValueObject):
    """The stored data a step's criteria are decided from: its live results and the checks on them, the approvals
    given since it last started, the resource kinds of the claims its session still holds and its findings that lack
    a citation whose latest fact check passed (their ids); ``earlier`` holds other steps' results by key.
    ``approvals``: for each role the step's approvals name, how many of the members who approved count toward it
    (D848), each toward one role only (``approvals_counted``, D859); ``approvers``: those members."""

    results: tuple[ResultFact, ...] = ()
    checks: tuple[CheckFact, ...] = ()
    approvals: tuple[tuple[str, int], ...] = ()
    approvers: frozenset[uuid.UUID] = field(default_factory=frozenset[uuid.UUID])
    open_claim_kinds: frozenset[str] = field(default_factory=frozenset[str])
    uncited_findings: tuple[uuid.UUID, ...] = ()
    earlier: tuple[tuple[str, tuple[ResultFact, ...]], ...] = ()
    forward: tuple[tuple[str, str], ...] = ()
    """The forward outcome of each step a ``step_closed`` criterion names without an outcome, by key."""

    def forward_of(self, key: str) -> str | None:
        return next((outcome for name, outcome in self.forward if name == key), None)

    def counted(self, kind: str, results: Iterable[ResultFact] | None = None) -> list[ResultFact]:
        return [
            r for r in (self.results if results is None else results) if r.kind == kind and r.state not in _NOT_COUNTED
        ]

    def of_step(self, key: str) -> tuple[ResultFact, ...]:
        return next((results for name, results in self.earlier if name == key), ())

    def approvals_by(self, role: str) -> int:
        return next((count for name, count in self.approvals if name == role), 0)


@dataclass(frozen=True, slots=True)
class Need(ValueObject):
    """One thing a step still needs: a criterion type of the playbook language or ``result``, ``check``,
    ``approval``, ``input``; the ``criterion`` as the playbook states it, for the 409's ``criterion`` member."""

    type: str
    detail: str
    criterion: tuple[tuple[str, Any], ...] = ()

    def body(self) -> dict[str, str]:
        return {"type": self.type, "detail": self.detail}

    def statement(self) -> dict[str, Any]:
        return {key: _thawed(value) for key, value in self.criterion}


def _closed(run: ProgressRun, key: str, outcome: str | None, forward: str | None) -> bool:
    """Every instance of the step closed: with ``outcome`` when named, else never with an outcome other than its
    ``forward`` one, so a close with changes requested does not count (D957); a skip, or a confirmed close, records
    no outcome and counts. A close left unverified does not count until it is confirmed (``review_pass``) or the step
    is closed again with its evidence (D229)."""
    instances = [step for step in run.steps if step.definition_key == key]
    return bool(instances) and all(
        step.state.closed
        and step.state is not StepState.UNVERIFIED
        and (
            step.outcome == outcome
            if outcome is not None
            else forward is None or step.outcome is None or step.outcome == forward
        )
        for step in instances
    )


def _unverified(run: ProgressRun, key: str) -> bool:
    return any(step.definition_key == key and step.state is StepState.UNVERIFIED for step in run.steps)


def _label(run: ProgressRun, key: str) -> str:
    step = next((step for step in run.steps if step.definition_key == key), None)
    return f"step {step.number}. {step.name}" if step is not None else f"step {key}"


def _criterion_need(criterion: Criterion, run: ProgressRun, facts: StepFacts) -> Need | None:
    """None when the criterion holds; ``results_valid``, ``checks_passed`` and ``approvals_given`` are decided with
    the step's required lists (``_required_needs``)."""
    kind = criterion.type
    statement = criterion.statement
    if kind == STEP_CLOSED:
        key, outcome = str(criterion.get("step")), criterion.get("outcome")
        forward = None if outcome else facts.forward_of(key)
        if _closed(run, key, outcome, forward):
            return None
        detail = f"{_label(run, key)} closed" + (f" with {outcome or forward}" if outcome or forward else "")
        if _unverified(run, key):
            detail += ", confirmed or closed again with evidence (it closed unverified)"
        return Need(kind, detail, statement)
    if kind == INPUT_PRESENT:
        name = str(criterion.get("input"))
        return None if any(value.name == name for value in run.inputs) else Need(kind, f"input {name}", statement)
    if kind == RESULTS_PRESENT:
        result_kind, minimum = str(criterion.get("kind")), int(criterion.get("min", 1))
        source = criterion.get("from_step")
        pool = facts.of_step(str(source)) if source else None
        found = len(facts.counted(result_kind, pool))
        if found >= minimum:
            return None
        where = f" from {_label(run, str(source))}" if source else ""
        return Need(
            kind, f"{minimum - found} more {result_kind} result{'s' if minimum - found > 1 else ''}{where}", statement
        )
    if kind == NO_OPEN_CLAIMS:
        held = sorted(set(criterion.get("resource_kinds", ())) & facts.open_claim_kinds)
        return Need(kind, f"no open {', '.join(held)} claims", statement) if held else None
    if kind == FINDINGS_CITED:
        if not facts.uncited_findings:
            return None
        named = ", ".join(encode("res", finding) for finding in facts.uncited_findings)
        noun = "finding" if len(facts.uncited_findings) == 1 else "findings"
        return Need(kind, f"{noun} {named} cited with a passed fact check", statement)
    if kind == CRITERION:
        return Need(kind, str(criterion.get("text")), statement)
    return None


def entry_needs(run: ProgressRun, definition: StepDefinition, facts: StepFacts) -> list[Need]:
    """What the step needs to start (R49.3): its entry criteria in the playbook's order. The inputs it reads are the
    run's: a start refuses one the playbook requires and does not name (``input_values``)."""
    return [need for need in (_criterion_need(c, run, facts) for c in definition.entry) if need is not None]


def _required_needs(definition: StepDefinition, facts: StepFacts) -> list[Need]:
    needs: list[Need] = []
    for required in definition.results:
        found = len(facts.counted(required.kind))
        if found < required.min:
            missing = required.min - found
            needs.append(
                Need(
                    "result",
                    f"{missing} {required.kind} result{'s' if missing > 1 else ''}",
                    (("kind", required.kind), ("type", "result")),
                )
            )
        elif required.max is not None and found > required.max:
            needs.append(
                Need(
                    "result",
                    f"at most {required.max} {required.kind} results",
                    (("kind", required.kind), ("type", "result")),
                )
            )
    for required in definition.checks:
        kinds = {r.id: r.kind for r in facts.results if r.state not in _NOT_COUNTED}
        passed = [
            check
            for check in facts.checks
            if check.kind == required.kind
            and check.passed
            and check.independent
            and check.result_id in kinds
            and (required.on is None or kinds[check.result_id] == required.on)
        ]
        if len(passed) < required.min:
            on = f" on {required.on}" if required.on else ""
            needs.append(
                Need(
                    "check",
                    f"{required.min - len(passed)} passed {required.kind} check{on} by someone independent",
                    (("kind", required.kind), ("type", "check")),
                )
            )
    return needs


NO_APPROVER: Final = "no member can give it now"


def without_approvers(needs: Sequence[Need], roles: Collection[str]) -> list[Need]:
    """``Step.needs`` when no member may give the approvals of ``roles`` now: each of their approval needs names the
    role and says that no member can give it (D121)."""
    return [
        replace(need, detail=f"{need.detail}: {NO_APPROVER}")
        if need.type == "approval" and dict(need.criterion).get("role") in roles
        else need
        for need in needs
    ]


MOST_EXCLUSIVE_FIRST: Final = (REQUESTER, LEAD, "maintainer", "contributor", "viewer")
"""The roles an approval can meet, the fewest holders first: the run's starter alone holds ``requester``, the leads
of the project's owning team ``lead`` and every role after it (a team lead maintains the team's projects, R2.12),
and a project role's holders every role after it."""


def approvals_counted(
    required: Sequence[RequiredApproval], held: Mapping[uuid.UUID, Collection[str]]
) -> tuple[tuple[str, int], ...]:
    """For each role ``required`` names, in its order, how many of the approvers (``held``: the roles each holds)
    count toward it. An approval meets one role only (D859): each, in id order, counts toward the most exclusive role
    it holds that still lacks approvals. Since the roles nest, that counts as many approvals as can count and leaves
    open the roles more members can still give."""
    room = {approval.role: approval.count for approval in required}
    rank = {role: place for place, role in enumerate(MOST_EXCLUSIVE_FIRST)}
    met = dict.fromkeys(room, 0)
    for member in sorted(held, key=str):
        open_roles = [role for role in held[member] if met.get(role, 0) < room.get(role, 0)]
        if open_roles:
            met[min(open_roles, key=lambda role: (rank.get(role, len(rank)), role))] += 1
    return tuple((approval.role, met[approval.role]) for approval in required)


def approvals_missing(definition: StepDefinition, facts: StepFacts) -> tuple[tuple[str, int], ...]:
    """For each role the step's approvals name, in its order, how many approvals by its holders are still missing:
    0 once they are given (D848)."""
    return tuple(
        (approval.role, max(0, approval.count - facts.approvals_by(approval.role))) for approval in definition.approvals
    )


def approval_needs(definition: StepDefinition, facts: StepFacts) -> list[Need]:
    """One need per role whose approvals are still missing, in the step's order (D848)."""
    return [
        Need(
            "approval",
            f"{missing} approval{'s' if missing > 1 else ''} by {role}",
            (("role", role), ("type", "approval")),
        )
        for role, missing in approvals_missing(definition, facts)
        if missing > 0
    ]


def exit_needs(run: ProgressRun, definition: StepDefinition, facts: StepFacts, *, attested: bool) -> list[Need]:
    """What the step needs to close with its forward outcome (R49.4): every required result, check and approval,
    then its other exit criteria, in the playbook's order. ``attested``: the person closing it states that each
    ``criterion`` holds (a close names the evidence), so those no longer count as missing."""
    needs = _required_needs(definition, facts)
    needs.extend(approval_needs(definition, facts))
    for criterion in definition.exit:
        if criterion.type in (RESULTS_VALID, CHECKS_PASSED, APPROVALS_GIVEN):
            continue
        if attested and criterion.type == CRITERION:
            continue
        need = _criterion_need(criterion, run, facts)
        if need is not None:
            needs.append(need)
    return needs


def done_needs(template: TemplateRequirements, facts: StepFacts) -> list[Need]:
    """What an item still needs before it is done (R41.4, R49.5): ``facts`` are its live results, the checks on them
    and its approvals by role. Its template's required checks, then its required approvals, as the single-step
    procedure's exit gate names them (ADR 0034 decision 6); the done-when criteria are the item's own."""
    gate = StepDefinition(
        key="work",
        name="Do the work",
        performer=Performer(role="contributor"),
        checks=template.checks,
        approvals=template.approvals,
    )
    return [*_required_needs(gate, facts), *approval_needs(gate, facts)]


def needs_of(run: ProgressRun, step: Step, definition: StepDefinition, facts: StepFacts) -> list[Need]:
    """``Step.needs``: to start for a pending step, to close for a running or blocked one, none once closed; a step
    that waits for its approvals was closed by someone who stated its criteria hold, so only what they cannot
    state remains."""
    if step.state is StepState.PENDING:
        return entry_needs(run, definition, facts)
    if step.state in (StepState.RUNNING, StepState.BLOCKED):
        return exit_needs(run, definition, facts, attested=step.awaiting_approvals)
    return []


def first_criterion(definition: StepDefinition, needs: Sequence[Need], *, entry: bool) -> dict[str, Any]:
    """The first failing criterion as the playbook states it: the 409's ``criterion`` member."""
    if not needs:
        return {}
    first = needs[0]
    criteria = definition.entry if entry else definition.exit
    matching = next((c for c in criteria if c.statement == first.criterion), None)
    return matching.body() if matching is not None else first.statement()


def joined_outcome(
    run: ProgressRun, definition: StepDefinition, *, closing: tuple[uuid.UUID, str] | None = None
) -> str | None:
    """The outcome the step's transitions fire on once every instance is closed or skipped (ADR 0034 decision 1,
    D761): the outcome every closed instance chose, else the first of the step's declared outcomes that any of them
    chose, or the forward one when every instance was skipped; None while an instance is open. ``closing`` reads the
    run as if that instance closed now with that outcome."""
    states: list[tuple[StepState, str | None]] = [
        (StepState.DONE, closing[1]) if closing is not None and step.id == closing[0] else (step.state, step.outcome)
        for step in run.steps
        if step.definition_key == definition.key
    ]
    if not states or any(state not in (StepState.DONE, StepState.SKIPPED) for state, _ in states):
        return None
    chosen = {outcome for state, outcome in states if state is StepState.DONE and outcome is not None}
    if len(chosen) == 1:
        return next(iter(chosen))
    return next((outcome for outcome in definition.outcomes if outcome in chosen), definition.forward)


def past_skipped(procedure: Procedure, run: ProgressRun, to: str) -> str:
    """The step a transition to ``to`` lands on (ADR 0034 decision 5): a step the run skipped stays skipped, and
    the transition passes on along its forward outcome to the next step the run takes, or ``end``."""
    seen: set[str] = set()
    while to != END and to not in seen:
        seen.add(to)
        instances = [step for step in run.steps if step.definition_key == to]
        definition = procedure.step(to)
        if not instances or definition is None or any(step.state is not StepState.SKIPPED for step in instances):
            return to
        to = definition.target(definition.forward) or to
    return to


def landings(procedure: Procedure, run: ProgressRun, definition: StepDefinition) -> list[tuple[str, Step | None]]:
    """Where each of the step's outcomes leads, in the playbook's order (R49.2): the run's step its transition lands
    on, past the steps the run skipped (its lowest number when the key has instances), or None when the run follows
    ``end``; an outcome whose target the run holds no step of is left out."""
    found: list[tuple[str, Step | None]] = []
    for outcome, to in definition.transitions:
        landing = past_skipped(procedure, run, to)
        if landing == END:
            found.append((outcome, None))
            continue
        instances = [step for step in run.steps if step.definition_key == landing]
        if instances:
            found.append((outcome, min(instances, key=lambda step: step.number)))
    return found


def requires_checks(definition: StepDefinition) -> bool:
    return bool(definition.checks)


# -- the values of a playbook's inputs --------------------------------------------------------------------------

TEXT_LIMITS: Final = {"text": 500, "long_text": 20_000, "uri": 2048}
"""The kinds a run keeps as stored text, with their lengths."""
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:\S+$")
_USERINFO = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://[^/?#]*@")
_HUMAN_ID = re.compile(r"^[A-Z]{1,3}-[0-9a-z]{11,13}$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _value_problem(kind: str, value: Any) -> str | None:
    """Why a value is not one of its kind; None when it is."""
    if kind in ("text", "long_text"):
        ok = isinstance(value, str) and value.strip() != "" and len(value) <= TEXT_LIMITS[kind]
        return None if ok else f"a text of 1 to {TEXT_LIMITS[kind]:,} characters"
    if kind == "uri":
        if not isinstance(value, str) or len(value) > TEXT_LIMITS["uri"] or not _SCHEME.match(value):
            return "an address with its scheme"
        return "an address without credentials" if _USERINFO.match(value) else None
    if kind in ("source", "member"):
        prefix = "src" if kind == "source" else "mbr"
        return None if isinstance(value, str) and is_typeid(value, prefix) else f"a {prefix}_ id"
    if kind == "item":
        return None if isinstance(value, str) and _HUMAN_ID.match(value) else "a work item's id"
    if kind in ("dataset", "document"):
        ok = isinstance(value, str) and value.strip() != "" and len(value) <= TEXT_LIMITS["uri"]
        return None if ok else f"a {kind} name of 1 to 2,048 characters"
    if kind == "date":
        if isinstance(value, str) and _DATE.match(value):
            try:
                dt.date.fromisoformat(value)
            except ValueError:
                return "a date"
            return None
        return "a date"
    if kind == "number":
        ok = isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
        return None if ok else "a number"
    return "a value of a known kind"


def input_values(procedure: Procedure, given: Mapping[str, Any]) -> list[tuple[InputDefinition, Any]]:
    """The start's input values by the playbook's inputs, in their order, each of its value kind; 422 with a
    pointer per input that is unknown, missing while required, or not of its kind."""
    known = {item.name for item in procedure.inputs}
    errors = [(f"/inputs/{name}", "not an input of this playbook") for name in sorted(given) if name not in known]
    values: list[tuple[InputDefinition, Any]] = []
    for definition in procedure.inputs:
        value = given.get(definition.name)
        if value is None:
            if definition.required:
                errors.append((f"/inputs/{definition.name}", "required"))
            continue
        problem = _value_problem(definition.value_kind, value)
        if problem is not None:
            errors.append((f"/inputs/{definition.name}", problem))
            continue
        values.append((definition, value))
    if errors:
        raise ValidationFailed("The inputs do not follow the playbook's inputs.", errors=errors)
    return values
