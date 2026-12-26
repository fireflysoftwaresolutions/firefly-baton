"""The procedure rules a playbook meets on top of its meta-schema (ADR 0034), and the references between definitions.

A playbook has unique step keys and a start step that exists; each step declares exactly one transition per
outcome it may close with and none for an outcome it does not declare; every target is a step or ``end``; every
step is reachable from the start and can reach the end; its criteria name existing steps, outcomes, inputs and
result kinds; its performers, results and checks name existing capabilities, result kinds and check kinds, and a
check applies to the result kind it is required on. An item type names existing check kinds, result kinds and a
procedure; a check kind applies to existing result kinds.

``Known`` holds the names of each definition kind the organization can use (built-in and its own). Problems are
``(pointer, message)`` with RFC 6901 pointers into the document.
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast

type Problem = tuple[str, str]
type Json = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Known:
    item_types: frozenset[str] = frozenset()
    result_kinds: frozenset[str] = frozenset()
    check_kinds: frozenset[str] = frozenset()
    capabilities: frozenset[str] = frozenset()
    playbooks: frozenset[str] = frozenset()
    """References (``baton:playbook/single-step@1``), since a procedure names an exact version."""
    applies_to: Mapping[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])
    """Check kind name → the result kinds it applies to (``*`` for any)."""


def _list(document: Json, key: str) -> list[Json]:
    return [cast("Json", item) for item in cast("list[Any]", document.get(key) or []) if isinstance(item, Mapping)]


def _reachable(start: str, edges: Mapping[str, set[str]]) -> set[str]:
    seen = {start}
    queue = deque([start])
    while queue:
        for target in edges.get(queue.popleft(), set()):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


def _applies(known: Known, check_kind: str, on: str) -> bool:
    return bool({"*", on} & known.applies_to.get(check_kind, frozenset()))


def _criterion(criterion: Json, at: str, steps: Mapping[str, Json], inputs: set[str], known: Known) -> list[Problem]:
    kind = criterion.get("type")
    if kind == "step_closed":
        target = steps.get(str(criterion.get("step")))
        if target is None:
            return [(f"{at}/step", f"names unknown step {criterion.get('step')!r}")]
        if "outcome" in criterion and criterion["outcome"] not in cast("list[Any]", target.get("outcomes") or []):
            return [(f"{at}/outcome", f"step {criterion.get('step')!r} cannot close with {criterion['outcome']!r}")]
    elif kind == "input_present" and criterion.get("input") not in inputs:
        return [(f"{at}/input", f"names unknown input {criterion.get('input')!r}")]
    elif kind == "results_present":
        found: list[Problem] = []
        if criterion.get("kind") not in known.result_kinds:
            found.append((f"{at}/kind", f"names unknown result kind {criterion.get('kind')!r}"))
        if "from_step" in criterion and criterion["from_step"] not in steps:
            found.append((f"{at}/from_step", f"names unknown step {criterion['from_step']!r}"))
        return found
    return []


def _step(
    step: Json, at: str, playbook: Json, steps: Mapping[str, Json], inputs: set[str], known: Known
) -> tuple[list[Problem], set[str]]:
    found: list[Problem] = []
    outcomes = [str(outcome) for outcome in cast("list[Any]", step.get("outcomes") or [])]
    performer = cast("Json", step.get("performer") or {})
    if "capability" in performer and performer["capability"] not in known.capabilities:
        found.append((f"{at}/performer/capability", f"capability {performer['capability']!r} does not exist"))
    for index, name in enumerate(cast("list[Any]", step.get("inputs") or [])):
        if name not in inputs:
            found.append((f"{at}/inputs/{index}", f"input {name!r} is not a playbook input"))
    for index, result in enumerate(_list(step, "results")):
        if result.get("kind") not in known.result_kinds:
            found.append((f"{at}/results/{index}/kind", f"result kind {result.get('kind')!r} does not exist"))
        if "max" in result and int(result["max"]) < int(result.get("min", 1)):
            found.append((f"{at}/results/{index}/max", "max is below min"))
    for index, check in enumerate(_list(step, "checks")):
        check_kind = str(check.get("kind"))
        if check_kind not in known.check_kinds:
            found.append((f"{at}/checks/{index}/kind", f"check kind {check_kind!r} does not exist"))
        elif "on" in check and not _applies(known, check_kind, str(check["on"])):
            found.append((f"{at}/checks/{index}/on", f"check kind {check_kind!r} does not apply to {check['on']!r}"))
    for group in ("entry_criteria", "exit_criteria"):
        for index, criterion in enumerate(_list(step, group)):
            found += _criterion(criterion, f"{at}/{group}/{index}", steps, inputs, known)
    transitions = _list(step, "transitions")
    handled = Counter(str(transition.get("on")) for transition in transitions)
    for outcome in outcomes:
        if handled[outcome] != 1:
            found.append((f"{at}/transitions", f"outcome {outcome!r} has {handled[outcome]} transitions, not 1"))
    targets: set[str] = set()
    for index, transition in enumerate(transitions):
        on, target = str(transition.get("on")), str(transition.get("to"))
        if on not in outcomes:
            found.append((f"{at}/transitions/{index}/on", f"transition on undeclared outcome {on!r}"))
        if target != "end" and target not in steps:
            found.append((f"{at}/transitions/{index}/to", f"transition to unknown step {target!r}"))
        targets.add(target)
    if step.get("from_template") and playbook.get("name") != "single-step":
        found.append((f"{at}/from_template", "only the single-step procedure takes its requirements from the template"))
    return found, targets


def playbook_problems(playbook: Json, known: Known) -> list[Problem]:
    found: list[Problem] = []
    steps = _list(playbook, "steps")
    keys = [str(step.get("key")) for step in steps]
    found += [("/steps", f"step {key!r} appears {count} times") for key, count in Counter(keys).items() if count > 1]
    by_key = {str(step.get("key")): step for step in steps}
    inputs = {str(item.get("name")) for item in _list(playbook, "inputs")}
    start = str(playbook.get("start"))
    if start not in by_key:
        found.append(("/start", f"start step {start!r} does not exist"))
    item_type = playbook.get("item_type")
    if item_type is not None and item_type not in known.item_types:
        found.append(("/item_type", f"item type {item_type!r} does not exist"))
    edges: dict[str, set[str]] = {}
    reverse: dict[str, set[str]] = {}
    for index, step in enumerate(steps):
        problems, targets = _step(step, f"/steps/{index}", playbook, by_key, inputs, known)
        found += problems
        key = str(step.get("key"))
        edges[key] = targets
        for target in targets:
            reverse.setdefault(target, set()).add(key)
    if start in by_key:
        unreachable = sorted(set(by_key) - _reachable(start, edges))
        found += [(f"/steps/{keys.index(key)}", f"step {key!r} is not reachable from the start") for key in unreachable]
    stuck = sorted(set(by_key) - _reachable("end", reverse))
    found += [(f"/steps/{keys.index(key)}", f"step {key!r} can never reach the end") for key in stuck]
    return found


@dataclass(frozen=True, slots=True)
class DroppedCheck:
    """A check an item type's template requires on a result kind that no step of a playbook asks for: the problem at
    the playbook's steps, and the fields a client places it by (``Problem.errors[].required_check``)."""

    item_type: str
    kind: str
    on: str

    @property
    def problem(self) -> Problem:
        return (
            "/steps",
            f"the {self.item_type} template requires a {self.kind} check on {self.on}: no step asks for it",
        )

    @property
    def fields(self) -> dict[str, str]:
        return {"item_type": self.item_type, "kind": self.kind, "on": self.on}


def dropped_requirements(playbook: Json, template: Json, item_type: str) -> list[DroppedCheck]:
    """The checks ``template`` requires on a result kind that no step of ``playbook`` asks for, at the template's
    minimum: a playbook adds requirements, never removes them (ADR 0034 decision 4). A check without a result kind
    joins the steps that end the work whatever the playbook says (D760), so no step needs to name it."""
    asked = [check for step in _list(playbook, "steps") for check in _list(step, "checks")]
    found: list[DroppedCheck] = []
    for required in _list(template, "required_checks"):
        kind, on, least = required.get("kind"), required.get("on"), int(required.get("min", 1))
        if on is None:
            continue
        if not any(c.get("kind") == kind and c.get("on") == on and int(c.get("min", 1)) >= least for c in asked):
            found.append(DroppedCheck(item_type, str(kind), str(on)))
    return found


def item_type_problems(item_type: Json, known: Known) -> list[Problem]:
    found: list[Problem] = []
    if item_type.get("procedure") not in known.playbooks:
        found.append(("/procedure", f"procedure {item_type.get('procedure')!r} does not exist"))
    for index, check in enumerate(_list(item_type, "required_checks")):
        check_kind = str(check.get("kind"))
        if check_kind not in known.check_kinds:
            found.append((f"/required_checks/{index}/kind", f"check kind {check_kind!r} does not exist"))
        elif "on" in check and not _applies(known, check_kind, str(check["on"])):
            found.append(
                (f"/required_checks/{index}/on", f"check kind {check_kind!r} does not apply to {check['on']!r}")
            )
    for index, result_kind in enumerate(cast("list[Any]", item_type.get("result_kinds") or [])):
        if result_kind not in known.result_kinds:
            found.append((f"/result_kinds/{index}", f"result kind {result_kind!r} does not exist"))
    return found


def check_kind_problems(check_kind: Json, known: Known) -> list[Problem]:
    return [
        (f"/applies_to/{index}", f"applies to unknown result kind {name!r}")
        for index, name in enumerate(cast("list[Any]", check_kind.get("applies_to") or []))
        if name != "*" and name not in known.result_kinds
    ]
