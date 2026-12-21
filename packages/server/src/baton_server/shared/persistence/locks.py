"""Transaction-level advisory locks, in the lock order every command follows (data-model.md, "Transactions per
command"; claims.md, "Scopes and lock keys"):

1. claim-scope locks, ``hashtextextended('baton:claim-scope:' || org_id || ':' || scope, 0)``, all of a command's
   scopes in one call and in ascending key order, before any row lock;
2. aggregate rows (the repositories);
3. journal heads (``baton_journal_lock_head``, ascending chain id);
4. the live lock, ``hashtextextended('baton:live', 0)``, last (the live event writer, at commit).

The work item dependency lock, ``hashtextextended('baton:deps:' || org_id, 0)``, is taken before the dependency
rows it guards. Keys are computed by PostgreSQL, so they are the keys ``claims_scope_key_ck`` checks.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import text

from baton_server.shared.persistence.session import ambient_session

# PostgreSQL evaluates a volatile function of the select list after ORDER BY, so the locks are taken in key order.
_LOCK_SCOPES = text(
    "SELECT s.scope, s.key, pg_advisory_xact_lock(s.key) "
    "FROM (SELECT DISTINCT scope, hashtextextended('baton:claim-scope:' || CAST(:org_id AS text) || ':' || scope, 0) "
    "        AS key FROM unnest(CAST(:scopes AS text[])) AS scope) AS s "
    "ORDER BY s.key"
)
_DECISION_TIME = text("SELECT clock_timestamp()")
_LOCK_DEPENDENCIES = text("SELECT pg_advisory_xact_lock(hashtextextended('baton:deps:' || CAST(:org_id AS text), 0))")
_LOCK_LIVE = text("SELECT pg_advisory_xact_lock(hashtextextended('baton:live', 0))")

MAX_SCOPES = 50
"""Scopes per call: a session end locks its scopes in batches of this size (claims.md P13)."""


@dataclass(frozen=True, slots=True)
class LockedScopes:
    """The scopes a transaction holds, with their keys, and the decision time read right after the locks."""

    keys: dict[str, int]
    decided_at: dt.datetime


class ScopeLocks:
    """The advisory locks of the open unit of work; each lock is held until the transaction ends."""

    async def lock(self, org_id: uuid.UUID, scopes: Iterable[str]) -> LockedScopes:
        """Lock every scope of the command in one call, in ascending key order, then read the decision time.

        A command never calls this twice for claim scopes: two calls could take the keys out of order.
        """
        wanted = sorted(set(scopes))
        if not wanted:
            raise ValueError("at least one scope is required")
        if len(wanted) > MAX_SCOPES:
            raise ValueError(f"at most {MAX_SCOPES} scopes are locked in one transaction")
        if not isinstance(org_id, uuid.UUID):
            raise TypeError("org_id must be a UUID object")
        session = ambient_session()
        rows = await session.execute(_LOCK_SCOPES, {"org_id": str(org_id), "scopes": wanted})
        keys = {row[0]: int(row[1]) for row in rows}
        decided_at = (await session.execute(_DECISION_TIME)).scalar_one()
        return LockedScopes(keys=keys, decided_at=decided_at)

    async def lock_dependencies(self, org_id: uuid.UUID) -> None:
        """The organization's work item dependency lock (edges cross projects, so one key per organization)."""
        if not isinstance(org_id, uuid.UUID):
            raise TypeError("org_id must be a UUID object")
        await ambient_session().execute(_LOCK_DEPENDENCIES, {"org_id": str(org_id)})

    async def lock_live(self) -> None:
        """The global live lock (ADR 0007): live event ids are allocated in commit order under it."""
        await ambient_session().execute(_LOCK_LIVE)
