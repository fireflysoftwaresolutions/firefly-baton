"""Checks on results (R33.3): the command as safe words, the outcome, the output digest and who ran it.

The journal holds no command lines (R9.7), so only the program and its subcommands are kept: the program's base
name, then up to three following words of lowercase letters, digits and hyphens that start with a letter; every
other word becomes its length in angle brackets. ``uv run pytest tests/unit -q`` is kept as
``uv run pytest <10> <2>``, and ``git commit -m "fix the parser"`` as ``git commit <2> <14>``.
"""

from __future__ import annotations

import datetime as dt
import re
import shlex
import uuid
from dataclasses import dataclass
from typing import Final

from pyfly.domain import AggregateRoot

from baton_server.ledger.domain.results import CheckOutcome
from baton_server.ledger.domain.values import parse_enum
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Forbidden, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField

COMMAND_LIMIT: Final = 300
SUMMARY_LIMIT: Final = 2_000
SUBCOMMANDS: Final = 3
_PROGRAM: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_SUBCOMMAND: Final = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_DIGEST: Final = re.compile(r"^[0-9a-f]{64}$")


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:  # an unbalanced quote: fall back to the blanks
        return command.split()


def safe_command(command: str) -> str:
    """The safe words of a command line (module docstring); at most 300 characters, cut at a word."""
    words = _words(command)
    if not words:
        raise ValidationFailed("A check names the command it ran.", errors=[("/command", "required")])
    program = words[0].replace("\\", "/").rsplit("/", 1)[-1]
    kept = [program if _PROGRAM.match(program) else f"<{len(words[0])}>"]
    rest = words[1:]
    while rest and len(kept) <= SUBCOMMANDS and _PROGRAM.match(program) and _SUBCOMMAND.match(rest[0]):
        kept.append(rest.pop(0))
    kept.extend(f"<{len(word)}>" for word in rest)
    text = ""
    for word in kept:
        candidate = f"{text} {word}" if text else word
        if len(candidate) > COMMAND_LIMIT:
            break
        text = candidate
    return text


@dataclass(slots=True, eq=False)
class Check(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    result_id: uuid.UUID
    command: str
    outcome: CheckOutcome
    ran_at: dt.datetime
    output_sha256: str | None = None
    summary: TextField | None = None
    ran_by: Attribution | None = None
    """Who ran it, whole (data-model.md, "Attribution columns")."""

    @property
    def ran_by_session_id(self) -> uuid.UUID | None:
        return self.ran_by.session_id if self.ran_by is not None else None

    @property
    def ran_by_member_id(self) -> uuid.UUID | None:
        return (self.ran_by.member_id or self.ran_by.on_behalf_of) if self.ran_by is not None else None

    @property
    def ran_by_service_account_id(self) -> uuid.UUID | None:
        return self.ran_by.service_account_id if self.ran_by is not None else None

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        result_id: uuid.UUID,
        command: str,
        outcome: CheckOutcome | str,
        output_sha256: str | None,
        summary: TextField | None,
        ran_by: Attribution,
        now: dt.datetime,
    ) -> tuple[Check, list[EntryDraft]]:
        if len(command) > COMMAND_LIMIT:
            raise ValidationFailed("A command is at most 300 characters.", errors=[("/command", "too long")])
        if output_sha256 is not None and _DIGEST.match(output_sha256) is None:
            raise ValidationFailed(
                "output_sha256 is a SHA-256 in 64 lowercase hexadecimal digits.",
                errors=[("/output_sha256", "not a SHA-256")],
            )
        if summary is not None and len(summary.text) > SUMMARY_LIMIT:
            raise ValidationFailed("A summary is at most 2,000 characters.", errors=[("/summary", "too long")])
        if ran_by.member_id is None and ran_by.service_account_id is None:
            raise Forbidden("A check is run by a member, their agent or a service account.")
        chosen = parse_enum(CheckOutcome, outcome, "/outcome")
        check = cls(
            id=id,
            org_id=org_id,
            result_id=result_id,
            command=safe_command(command),
            outcome=chosen,
            ran_at=now,
            output_sha256=output_sha256,
            summary=summary if summary is not None and summary.text else None,
            ran_by=ran_by,
        )
        payload = {
            "result": str(result_id),
            "command": check.command,
            "outcome": chosen.value,
            "output_sha256": output_sha256,
        }
        texts = (check.summary,) if check.summary is not None else ()
        return check, [EntryDraft("check.recorded", "check", id, payload, texts)]
