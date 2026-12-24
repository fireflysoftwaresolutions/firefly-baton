"""The journal's paths of a source for the claims map (ADR 0046), as a pyfly ``@repository``: ``TouchedPaths``.

The journal names a path in ``journal_paths``, one row per path of an entry, keyed by the entry's chain, sequence
and recording time; the entry's project is in ``journal_entries``. The map reads the rows of roles ``edited``,
``committed`` and ``moved_to`` of one source in a time window, keeps the ones whose entry belongs to the project, and
groups them by their key cut some levels below the map's root, in path order (segment by segment in the C
collation, so a folder's groups come before a sibling that sorts after it as text) and a page at a time, in one
statement: ``journal_paths_key_ix`` gives the rows of the source under the root, each entry is checked by its primary
key (one partition, pruned by its time), and the newest touch of the last day of each group names who made it. Both
tables are the journal's: they are read by name only (layout.md), never through its models.
"""

from __future__ import annotations

import datetime as dt
import uuid

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import Boolean, DateTime, Integer, Text, TextualSelect, Uuid, bindparam, text

from baton_server.coordination.adapters.persistence.models import ClaimPatternModel
from baton_server.coordination.application.ports import TouchedPaths
from baton_server.coordination.domain.claims_map import TouchedPath
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel

TOUCHING_ROLES = ("edited", "committed", "moved_to")
"""The roles of a journaled path that count as a touch: a path claimed, checked or moved away is not one."""

_TOUCHED = """
WITH touched AS (
  SELECT string_to_array(p.path_key, '/') AS parts, p.path, p.recorded_at, p.chain_id, p.seq
    FROM baton.journal_paths p
   WHERE p.org_id = :org_id AND p.source_id = :source_id
     AND p.role IN ('edited', 'committed', 'moved_to')
     AND p.recorded_at > :since{until}{under}
     AND EXISTS (SELECT 1 FROM baton.journal_entries e
                  WHERE e.org_id = p.org_id AND e.chain_id = p.chain_id AND e.seq = p.seq
                    AND e.recorded_at = p.recorded_at AND e.project_id = :project_id)
), grouped AS (
  SELECT t.parts[1:(:cut)] COLLATE "C" AS cut,
         max(t.recorded_at) AS last_at,
         bool_or(cardinality(t.parts) > :cut) AS deeper,
         (array_agg(t.path ORDER BY t.recorded_at DESC, t.chain_id, t.seq DESC))[1] AS latest_path,
         max(t.recorded_at) FILTER (WHERE t.recorded_at > :recent_since) AS recent_at,
         (array_agg(t.chain_id ORDER BY t.recorded_at DESC, t.chain_id, t.seq DESC)
            FILTER (WHERE t.recorded_at > :recent_since))[1] AS recent_chain,
         (array_agg(t.seq ORDER BY t.recorded_at DESC, t.chain_id, t.seq DESC)
            FILTER (WHERE t.recorded_at > :recent_since))[1] AS recent_seq
    FROM touched t{after}
   GROUP BY 1
   ORDER BY 1
   LIMIT :limit
)
SELECT array_to_string(g.cut, '/') AS key,
       array_to_string((string_to_array(g.latest_path, '/'))[1:(:cut)], '/') AS path, g.last_at, g.deeper, g.recent_at,
       e.trust, e.member_id, e.agent_id, e.device_id, e.device_label, e.session_id, e.lane_id, e.service_account_id,
       e.on_behalf_member_id, e.activity_id, e.item_id
  FROM grouped g
  LEFT JOIN baton.journal_entries e
    ON e.org_id = :org_id AND e.chain_id = g.recent_chain AND e.seq = g.recent_seq AND e.recorded_at = g.recent_at
 ORDER BY g.cut
"""

_UNDER = (
    "\n     AND p.path_key >= :under AND p.path_key < :beyond"
    "\n     AND (p.path_key = :under OR starts_with(p.path_key, :below))"
)
"""The rows at ``under`` or below it: a key range of the index (``'/'`` sorts right before ``'0'``), then the exact
test, since a key such as ``src-old`` also falls inside the range of ``src``."""


_AFTER = '\n   WHERE t.parts[1:(:cut)] COLLATE "C" > string_to_array(:after, \'/\') COLLATE "C"'
"""The groups after a page's last key, compared as the groups are ordered (by their segments)."""


def touched_statement(
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    *,
    under_key: str,
    levels: int,
    since: dt.datetime,
    until: dt.datetime | None,
    recent_since: dt.datetime,
    limit: int,
    after_key: str | None = None,
) -> TextualSelect:
    """The one statement of :meth:`SqlTouchedPaths.touched`; the plan suite measures it as sent. ``after_key`` (a
    group key of an earlier page) keeps the groups after it in path order."""
    if levels < 1:
        raise ValueError("a map groups at least one level below its root")
    depth = len(under_key.split("/")) if under_key else 0
    # Reviewed by the Security engineer: _TOUCHED takes only fixed fragments the module chooses (_UNDER, _AFTER, the
    # until clause), and every value is a bound parameter below, never request input.
    statement = text(  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        _TOUCHED.format(
            until="\n     AND p.recorded_at <= :until" if until is not None else "",
            under=_UNDER if under_key else "",
            after=_AFTER if after_key is not None else "",
        )
    )
    binds = [
        bindparam("org_id", org_id, type_=Uuid()),
        bindparam("project_id", project_id, type_=Uuid()),
        bindparam("source_id", source_id, type_=Uuid()),
        bindparam("since", since, type_=DateTime(timezone=True)),
        bindparam("recent_since", recent_since, type_=DateTime(timezone=True)),
        bindparam("cut", depth + levels, type_=Integer()),
        bindparam("limit", limit, type_=Integer()),
    ]
    if until is not None:
        binds.append(bindparam("until", until, type_=DateTime(timezone=True)))
    if after_key is not None:
        binds.append(bindparam("after", after_key, type_=Text()))
    if under_key:
        binds.extend(
            [
                bindparam("under", under_key, type_=Text()),
                bindparam("beyond", under_key + "0", type_=Text()),
                bindparam("below", under_key + "/", type_=Text()),
            ]
        )
    return statement.bindparams(*binds).columns(
        key=Text(), path=Text(), last_at=DateTime(timezone=True), deeper=Boolean(), recent_at=DateTime(timezone=True)
    )


def _attribution(org_id: uuid.UUID, row: object) -> Attribution | None:
    trust = getattr(row, "trust", None)
    if getattr(row, "recent_at", None) is None or trust is None:
        return None
    label = getattr(row, "device_label", None)
    return Attribution(
        org_id=org_id,
        trust=TrustLevel(trust),
        member_id=getattr(row, "member_id", None),
        agent_id=getattr(row, "agent_id", None),
        device_id=getattr(row, "device_id", None),
        device_label=DeviceLabel(label) if label is not None else None,
        session_id=getattr(row, "session_id", None),
        lane_id=getattr(row, "lane_id", None),
        service_account_id=getattr(row, "service_account_id", None),
        on_behalf_of=getattr(row, "on_behalf_member_id", None),
        activity_id=getattr(row, "activity_id", None),
        item_id=getattr(row, "item_id", None),
    )


@repository
class SqlTouchedPaths(Repository[ClaimPatternModel, tuple[uuid.UUID, uuid.UUID, int]], TouchedPaths):
    """``TouchedPaths``: the journaled paths beside the claimed ones (``claim_patterns``) of the claims map."""

    async def touched(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        *,
        under_key: str,
        levels: int,
        since: dt.datetime,
        until: dt.datetime | None,
        recent_since: dt.datetime,
        limit: int,
        after_key: str | None = None,
    ) -> list[TouchedPath]:
        """The groups of :func:`touched_statement` after ``after_key`` (None: from the first), in path order, at most
        ``limit``."""
        if limit < 1:
            return []
        rows = await self._require_session().execute(
            touched_statement(
                org_id,
                project_id,
                source_id,
                under_key=under_key,
                levels=levels,
                since=since,
                until=until,
                recent_since=recent_since,
                limit=limit,
                after_key=after_key,
            )
        )
        found: list[TouchedPath] = []
        for row in rows:
            by = _attribution(org_id, row)
            found.append(
                TouchedPath(
                    key=row.key,
                    path=row.path,
                    last_at=row.last_at,
                    deeper=bool(row.deeper),
                    recent_at=row.recent_at if by is not None else None,
                    recent_by=by,
                )
            )
        return found
