"""Check that contracts/openapi.yaml reads as one YAML document, with no key given twice in any mapping.

Two mistakes keep coming back in a contract written by hand, and Redocly reports neither in plain terms:

- a mapping key given twice: ``yaml.safe_load`` keeps the last value without a word, so an operation's earlier
  responses, a schema's earlier properties or a parameter's earlier description silently vanish;
- a plain (unquoted) scalar that holds ``': '`` or ends with ``':'``, such as a pattern ``^(doc|named):`` or a
  sentence with a colon in a description: YAML reads the colon as a key, and the document no longer loads.

Usage: uv run --frozen --only-group contracts python tools/check_openapi_yaml.py [FILE]
"""

from __future__ import annotations

import sys
from collections.abc import Hashable
from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "openapi.yaml"


class UniqueKeyLoader(yaml.SafeLoader):
    """A safe loader that refuses a mapping key given twice, where ``yaml.safe_load`` keeps the last one."""

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Hashable, Any]:
        seen: dict[object, int] = {}
        for key_node, _ in node.value:
            key: object = self.construct_object(key_node, deep=True)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if key in seen:
                raise ConstructorError(
                    None, None, f"the key {key!r} is given twice (first on line {seen[key]})", key_node.start_mark
                )
            seen[key] = key_node.start_mark.line + 1
        return super().construct_mapping(node, deep=deep)


def problems(text: str) -> list[str]:
    """What is wrong with ``text`` as the contract's YAML; empty when it loads with every key once."""
    try:
        yaml.load(text, Loader=UniqueKeyLoader)  # noqa: S506 - a SafeLoader subclass
    except ConstructorError as error:
        return [f"line {error.problem_mark.line + 1}: {error.problem}" if error.problem_mark else str(error.problem)]
    except yaml.MarkedYAMLError as error:
        where = f"line {error.problem_mark.line + 1}" if error.problem_mark else "the document"
        hint = ""
        if error.problem and "mapping values are not allowed" in error.problem:
            hint = ": a plain scalar holds ': ' or ends with ':'; quote it ('...')"
        return [f"{where}: {error.problem}{hint}"]
    return []


def main(argv: list[str]) -> int:
    path = Path(argv[0]) if argv else CONTRACT
    found = problems(path.read_text(encoding="utf-8"))
    for problem in found:
        print(f"{path}: {problem}", file=sys.stderr)
    if not found:
        print(f"{path}: loads, every mapping key once")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
