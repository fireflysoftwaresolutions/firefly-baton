"""What a playbook document says about itself for a list (R45, ADR 0034): its title and description, the item
type it serves, how many steps it has and the capabilities its steps name. Starting and following a run is the
execution context's."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast


@dataclass(frozen=True, slots=True)
class PlaybookOutline:
    title: str
    description: str
    item_type: str | None
    steps: int
    capabilities: tuple[str, ...]

    @classmethod
    def of(cls, document: Mapping[str, Any]) -> PlaybookOutline:
        steps = [cast("Mapping[str, Any]", step) for step in cast("list[Any]", document.get("steps") or [])]
        capabilities: set[str] = set()
        for step in steps:
            performer = step.get("performer")
            if isinstance(performer, Mapping) and "capability" in performer:
                capabilities.add(str(cast("Mapping[str, Any]", performer)["capability"]))
        item_type = document.get("item_type")
        return cls(
            title=str(document.get("title", "")),
            description=str(document.get("description", "")),
            item_type=str(item_type) if item_type is not None else None,
            steps=len(steps),
            capabilities=tuple(sorted(capabilities)),
        )
