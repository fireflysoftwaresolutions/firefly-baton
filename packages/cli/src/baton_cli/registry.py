"""How a command module adds its commands to the parser: one call per command, with its handler and examples.

Every command gets ``--json`` and ``--debug``; a read gets ``--as-of`` (R51) and, when the operation also answers
Markdown, ``--markdown`` (R31.5). The handler is called with the context and the parsed options and returns the exit
code.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from baton_cli.context import Context

Handler = Callable[[Context, argparse.Namespace], int]
AS_OF_HELP = "read as of a past moment: a journal position such as 1204330, or a time such as 2026-12-20T17:00:00Z"


def _epilog(examples: tuple[str, ...]) -> str | None:
    if not examples:
        return None
    return "examples:\n" + "\n".join(f"  {line}" for line in examples)


class Commands:
    """A level of subcommands: ``baton <name>``, or ``baton <group> <name>``."""

    def __init__(self, sub: Any, common: argparse.ArgumentParser) -> None:
        self._sub = sub
        self.common = common

    def add(
        self,
        name: str,
        help_text: str,
        handler: Handler | None = None,
        *,
        read: bool = False,
        markdown: bool = False,
        examples: tuple[str, ...] = (),
    ) -> argparse.ArgumentParser:
        parser: argparse.ArgumentParser = self._sub.add_parser(
            name,
            help=help_text,
            description=help_text,
            epilog=_epilog(examples),
            parents=[self.common],
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        if read:
            parser.add_argument("--as-of", dest="as_of", metavar="<position or time>", help=AS_OF_HELP)
        if markdown:
            parser.add_argument("--markdown", action="store_true", help="print Markdown for a handoff note")
        if handler is not None:
            parser.set_defaults(handler=handler)
        return parser

    def group(self, name: str, help_text: str, *, examples: tuple[str, ...] = ()) -> Commands:
        """``baton <name> <action>``: a command whose actions are its own subcommands."""
        parser = self.add(name, help_text, examples=examples)
        actions = parser.add_subparsers(dest=f"{name.replace('-', '_')}_action", metavar="<action>", required=True)
        return Commands(actions, self.common)
