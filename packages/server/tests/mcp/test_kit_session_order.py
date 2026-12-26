"""Every MCP tool reads ``call.principal`` only after it resolved its session (``ToolKit.session`` or
``optional_session``), which binds the call to that session and its agent (contracts/mcp.md "Sessions"). A principal
read before then is the caller unbound: a command sent with it would journal no session and no agent, or the wrong
ones. A static check of the tool modules' source, since a tool that does this still answers correctly."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TypeGuard

TOOLS = Path(__file__).resolve().parents[2] / "src" / "baton_server" / "integration" / "mcp" / "tools"
BINDERS = frozenset({"session", "optional_session"})


def binds(node: ast.AST) -> TypeGuard[ast.Call]:
    """``self._kit.session(…)`` or ``self._kit.optional_session(…)``."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in BINDERS
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "_kit"
    )


def early_reads(source: str) -> tuple[int, list[str]]:
    """How many functions resolve a session, and each ``.principal`` read that comes before the first resolution in
    its function, as ``name:line``."""
    resolving, early = 0, []
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        first = min((node.lineno for node in ast.walk(function) if binds(node)), default=None)
        if first is None:
            continue
        resolving += 1
        early.extend(
            f"{function.name}:{node.lineno}"
            for node in ast.walk(function)
            if isinstance(node, ast.Attribute) and node.attr == "principal" and node.lineno < first
        )
    return resolving, early


def test_the_check_finds_a_principal_read_before_the_session_is_resolved() -> None:
    source = (
        "class Tools:\n"
        "    async def claim(self, call):\n"
        "        principal = call.principal\n"
        "        session = await self._kit.session(call)\n"
        "        return principal, session\n"
        "    async def later(self, call):\n"
        "        session = await self._kit.optional_session(call)\n"
        "        return call.principal, session\n"
    )
    assert early_reads(source) == (2, ["claim:3"])


def test_no_tool_reads_the_principal_before_its_session_is_resolved() -> None:
    resolving, early = 0, []
    for module in sorted(TOOLS.glob("*.py")):
        if module.name == "kit.py":  # the binder itself
            continue
        count, found = early_reads(module.read_text(encoding="utf-8"))
        resolving += count
        early.extend(f"{module.name}:{read}" for read in found)
    assert resolving >= 30, "the check saw the tools that resolve a session"
    assert early == []
