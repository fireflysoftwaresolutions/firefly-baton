"""What the export reads about one member, per category of the processing notice, on PostgreSQL.

Each category is a ``PersonalDataSource`` bean that reads its tables directly, read-only, as the journal reads
``organizations``: the owning contexts' published interfaces have no member-data read yet, and a context that adds
one can answer its category with a bean of its own instead. Every query names the organization and the member, so
the tenant policy and the filter agree; rows come back in a fixed order (time, then id). Ids are TypeIDs where
their kind has one; hashes are never read (tokens and cookies as metadata only), nor a sign-in attempt's secrets;
texts carry their bodies, and a record whose text names the member another person wrote carries that text's body too.
The work that names her as its object is listed as references only (``named_in_work``), and a mention's texts are
withheld, and never read, when the API would not show them to her when the copy is generated.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Final

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import text

from baton_protocol.ids import encode
from baton_server.privacy.adapters.persistence.models import DataRequestModel
from baton_server.privacy.application.ports import ExportReads, MemberProfiles, PersonalDataSource, Record
from baton_server.privacy.domain.requests import EXPORT_SNAPSHOT_LIMIT

type Row = Mapping[Any, Any]

# The TypeID prefix of each id column the sources read (ADR 0020); other uuids read as plain strings.
PREFIX_OF_COLUMN: Final[Mapping[str, str]] = {
    "member_id": "mbr",
    "on_behalf_member_id": "mbr",
    "team_id": "team",
    "device_id": "dev",
    "agent_id": "agt",
    "actor_agent_id": "agt",
    "session_id": "ses",
    "baton_session_id": "ses",
    "project_id": "prj",
    "project_ids": "prj",
    "item_id": "itm",
    "activity_id": "act",
    "step_id": "stp",
    "lane_id": "lan",
    "claim_id": "clm",
    "provider_id": "idp",
    "identity_id": "idn",
    "created_by_member_id": "mbr",
    "service_account_id": "sva",
    "provider_test_id": "ipt",
    "identity_link_id": "lnk",
    "source_id": "src",
    "delegation_id": "dlg",
    "runner_environment_id": "rne",
    "reason_text_id": "txt",
    "revoked_reason_text_id": "txt",
    "summary_text_id": "txt",
    "note_text_id": "txt",
    "invited_by": "mbr",
    "granted_by": "mbr",
    "requested_by": "mbr",
    "approved_by": "mbr",
    "entry_id": "jre",
    "provider": "idp",
}

# The prefix of a mention's source by its type: a plan revision's mention holds the plan's id, a note section's the
# project's (the source_id column's own prefix, ``src``, is a source of work's, which a mention never names).
MENTION_SOURCE_PREFIX: Final[Mapping[str, str]] = {
    "comment": "cmt",
    "item": "itm",
    "plan_revision": "pln",
    "note_section": "prj",
    "handoff": "hof",
}

# The prefix of each kind of record that names the member as its object (MemberExportNamedRecord).
NAMED_RECORD_PREFIX: Final[Mapping[str, str]] = {
    "item": "itm",
    "run_step": "stp",
    "handoff": "hof",
    "request": "req",
    "decision": "dec",
    "plan": "pln",
    "project": "prj",
    "progress_run": "run",
    "workstream": "ini",
    "lesson": "lsn",
}


def email_key(email: str | None) -> str | None:
    """An email in the one form joining compares emails in: the whole address trimmed, NFC and case-folded; None for
    an empty one (the identity context's ``joining.email_key``, which this context may not import)."""
    if email is None:
        return None
    key = unicodedata.normalize("NFC", email.strip()).casefold()
    return key or None


def _id(prefix: str | None, value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return encode(prefix, value) if prefix is not None else str(value)
    if isinstance(value, list | tuple):
        return [_id(prefix, item) for item in value]
    return value


def record_of(row: Row, id_prefix: str | None, **fixed: Any) -> Record:
    """A row as an export record: ``id`` with the table's prefix, id columns with theirs, everything else as read."""
    out: Record = dict(fixed)
    for name, value in row.items():
        out[name] = _id(id_prefix if name == "id" else PREFIX_OF_COLUMN.get(name), value)
    return out


_PARAMETER = re.compile(r"(?<![:\w]):(\w+)")
"""A statement's named parameter (``:member_id``), never a cast (``::uuid``)."""


def _text_ids(texts: Any) -> Any:
    """A JSON list of texts read with their uuids as strings, each ``text_id`` as its TypeID."""
    if not isinstance(texts, list):
        return texts
    return [{**text, "text_id": encode("txt", uuid.UUID(text["text_id"]))} for text in texts]


class _Source(Repository[DataRequestModel, tuple[uuid.UUID, uuid.UUID]], PersonalDataSource):
    """A category read by one or more statements, each with ``:org_id`` and ``:member_id`` (and ``:member_text``, the
    member's id as the text a journal subject or payload holds), plus what ``bound`` adds."""

    category: ClassVar[str]
    statements: ClassVar[Sequence[tuple[str, str | None, str]]]
    """``(record kind, id prefix, SQL)`` per statement; the record kind is written as ``record`` when a category
    holds more than one kind."""

    async def bound(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[str, Any]:
        """More values the statements bind, read before them."""
        return {}

    def kept(self, kind: str, record: Record, bound: Mapping[str, Any]) -> Record | None:
        """The record as the export holds it, or None to leave it out."""
        return record

    async def records(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[Record]:
        session = self._require_session()
        bound = {"org_id": org_id, "member_id": member_id, "member_text": str(member_id)}
        bound |= await self.bound(org_id, member_id)
        found: list[Record] = []
        several = len(self.statements) > 1
        for kind, prefix, sql in self.statements:
            used = set(_PARAMETER.findall(sql))
            rows = (await session.execute(text(sql), {name: bound[name] for name in sorted(used)})).mappings()
            fixed = {"record": kind} if several else {}
            for row in rows:
                record = self.kept(kind, record_of(row, prefix, **fixed), bound)
                if record is not None:
                    found.append(record)
        return found


class _ByEmailKey(_Source):
    """A category that also reads records which carry an email: SQL narrows them to the addresses whose trimmed
    lowercase form is her email's key, and every address beyond ASCII; her email's key decides (``kept``)."""

    async def bound(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[str, Any]:
        found = await self._require_session().execute(
            text("SELECT m.email FROM baton.members m WHERE m.org_id = :org_id AND m.id = :member_id"),
            {"org_id": org_id, "member_id": member_id},
        )
        row = found.mappings().first()
        return {"email_key": email_key(row["email"]) if row is not None else None}

    @staticmethod
    def has_her_email(address: str | None, bound: Mapping[str, Any]) -> bool:
        key = bound["email_key"]
        return key is not None and email_key(address) == key


@repository
class IdentityRecords(_ByEmailKey):
    category = "identity"
    statements = (
        (
            "sign_in_identity",
            "idn",
            "SELECT i.id, i.provider_id, i.issuer, i.subject, i.pairwise_sub, i.linked_via, i.linked_at, "
            "i.last_sign_in_at, i.unlinked_at, i.unlinked_reason FROM baton.member_identities i "
            "WHERE i.org_id = :org_id AND i.member_id = :member_id ORDER BY i.linked_at, i.id",
        ),
        (
            "team_membership",
            None,
            "SELECT tm.team_id, t.name AS team_name, tm.role, tm.added_at FROM baton.team_members tm "
            "JOIN baton.teams t ON t.org_id = tm.org_id AND t.id = tm.team_id "
            "WHERE tm.org_id = :org_id AND tm.member_id = :member_id ORDER BY tm.added_at, tm.team_id",
        ),
        (
            # the note's words, whoever wrote them: a lead may mark the person away
            "away_period",
            "awy",
            "SELECT p.id, p.starts_on, p.ends_on, p.note_text_id, n.body AS note, p.created_at "
            "FROM baton.member_away_periods p LEFT JOIN baton.texts n ON n.org_id = p.org_id AND n.id = p.note_text_id "
            "WHERE p.org_id = :org_id AND p.member_id = :member_id ORDER BY p.created_at, p.id",
        ),
        (
            # the subject a cloud runner's workload token carries for the member, as a sign-in identity's
            "runner_subject",
            None,
            "SELECT r.environment_id AS runner_environment_id, e.platform, e.name AS environment_name, e.issuer, "
            "r.subject FROM baton.runner_member_subjects r "
            "JOIN baton.runner_environments e ON e.org_id = r.org_id AND e.id = r.environment_id "
            "WHERE r.org_id = :org_id AND r.member_id = :member_id ORDER BY r.environment_id, r.subject",
        ),
        (
            # the invitations she accepted and every one to her email: SQL narrows them to the addresses whose
            # lowercase form is her email's key, and every address beyond ASCII; her email's key decides (``kept``)
            "invitation",
            "inv",
            "SELECT v.id, v.email, v.oidc_issuer, v.oidc_subject, v.org_role, v.team_id, v.team_role, v.invited_by, "
            "v.expires_at, v.accepted_at, v.member_id, v.created_at FROM baton.invitations v "
            "WHERE v.org_id = :org_id AND (v.member_id = :member_id OR lower(btrim(v.email)) = :email_key "
            "OR octet_length(btrim(v.email)) <> char_length(btrim(v.email))) ORDER BY v.created_at, v.id",
        ),
        (
            "break_glass_admin",
            None,
            "SELECT b.named_at FROM baton.break_glass_admins b WHERE b.org_id = :org_id AND b.member_id = :member_id",
        ),
        (
            # the reason with its body, whoever wrote it, as an identity link's
            "project_grant",
            None,
            "SELECT g.project_id, p.name AS project_name, g.role, g.granted_by, g.granted_at, g.reason_text_id, "
            "r.body AS reason FROM baton.project_grants g JOIN baton.projects p ON p.org_id = g.org_id "
            "AND p.id = g.project_id LEFT JOIN baton.texts r ON r.org_id = g.org_id AND r.id = g.reason_text_id "
            "WHERE g.org_id = :org_id AND g.member_id = :member_id ORDER BY g.granted_at, g.project_id",
        ),
    )

    def kept(self, kind: str, record: Record, bound: Mapping[str, Any]) -> Record | None:
        if kind != "invitation" or record["member_id"] == encode("mbr", bound["member_id"]):
            return record
        return record if self.has_her_email(record["email"], bound) else None


@repository
class DeviceRecords(_Source):
    category = "devices"
    statements = (
        (
            "device",
            "dev",
            "SELECT d.id, d.kind, d.name, d.platform, d.os_version, d.connector_host, d.connector_auth, "
            "d.runner_platform, d.status, d.created_at, d.last_seen_at, d.revoked_at FROM baton.devices d "
            "WHERE d.org_id = :org_id AND d.member_id = :member_id ORDER BY d.created_at, d.id",
        ),
        (
            # the chat connectors whose earlier sign-ins she revoked
            "connector_revocation",
            None,
            "SELECT c.mcp_client_id, c.not_before FROM baton.connector_revocations c "
            "WHERE c.org_id = :org_id AND c.member_id = :member_id ORDER BY c.mcp_client_id",
        ),
    )


@repository
class DeviceRequestRecords(_Source):
    category = "device_requests"
    statements = (
        (
            "device_request",
            None,
            "SELECT a.id, a.requested_name, a.platform, a.os_version, a.purpose, a.ip_country, a.approved_name, "
            "a.status, a.created_at, a.expires_at FROM baton.device_authorizations a "
            "WHERE a.approved_org_id = :org_id AND a.approved_member_id = :member_id ORDER BY a.created_at, a.id",
        ),
    )


@repository
class PersonConfirmationRecords(_Source):
    """The member's person confirmations (ADR 0047): what was asked and how it ended, with baton's summary of the
    change as getPersonConfirmation shows it to her (null once erased: the erasure of a member its path names erases
    it), never the query's and the body's digests, as the tokens leave out their hashes."""

    category = "person_confirmations"
    statements = (
        (
            "person_confirmation",
            "pcf",
            "SELECT c.id, c.device_id, c.operation, c.method, c.path, c.state, c.summary_text_id, s.body AS summary, "
            "c.created_at, c.expires_at, c.decided_at, c.used_at FROM baton.person_confirmations c "
            "LEFT JOIN baton.texts s ON s.org_id = c.org_id AND s.id = c.summary_text_id "
            "WHERE c.org_id = :org_id AND c.member_id = :member_id ORDER BY c.created_at, c.id",
        ),
    )


@repository
class AgentRecords(_Source):
    category = "agents"
    statements = (
        (
            "agent",
            "agt",
            "SELECT a.id, a.host_kind, a.label, a.surfaces, a.created_at FROM baton.agents a "
            "WHERE a.org_id = :org_id AND a.member_id = :member_id ORDER BY a.created_at, a.id",
        ),
    )


@repository
class TokenRecords(_Source):
    category = "tokens"
    statements = (
        (
            "token",
            "tok",
            "SELECT t.id, t.kind, t.scopes, t.project_ids, t.device_id, t.session_id, t.created_at, t.expires_at, "
            "t.last_used_at, t.revoked_at, t.revoked_reason FROM baton.tokens t "
            "WHERE t.org_id = :org_id AND t.subject_member_id = :member_id ORDER BY t.created_at, t.id",
        ),
        (
            "console_session",
            None,
            "SELECT c.id, c.created_at, c.last_seen_at, c.expires_at, c.auth_time, c.ended_at "
            "FROM baton.console_sessions c WHERE c.org_id = :org_id AND c.member_id = :member_id "
            "ORDER BY c.created_at, c.id",
        ),
        (
            "delegation",
            "dlg",
            "SELECT d.id, d.service_account_id, d.scopes, d.project_ids, d.created_at, d.expires_at, d.revoked_at "
            "FROM baton.delegations d WHERE d.org_id = :org_id AND d.member_id = :member_id "
            "ORDER BY d.created_at, d.id",
        ),
    )


# The member's sessions and journal entries are theirs or made on their behalf: each read is two, one per column, so
# each can use its own index, and the second leaves out what the first found.
SESSION_COLUMNS = (
    "SELECT s.id, s.agent_id, s.device_id, s.project_id, s.on_behalf_member_id, s.host_kind, s.host_version, "
    "s.hooks_state, s.state, s.branch, s.started_at, s.last_activity_at, s.last_heartbeat_at, s.ended_at, "
    "s.end_reason FROM baton.sessions s"
)
ENTRY_COLUMNS = (
    "SELECT e.id, e.type, e.subject_type, e.subject_id, e.project_id, e.session_id, e.agent_id, e.device_id, "
    "e.on_behalf_member_id, e.trust, e.payload, e.recorded_at FROM baton.journal_entries e"
)
# The entries someone else made about her (D709): whose subject is her member record (a plain read on the subject
# index), and whose payload.member names her, which only ``baton_member_payload_entries`` reads through its index
# under the tenant policy (D714); a refused sign-in is a sign-in record, and what she made or was made on her behalf
# is a journal_entry already. Each carries who made it and its texts as field, text_id and body, a body null once
# erased; never the entry's agent, device or session, which identify the other person's agents and devices. The text
# references are read as typed columns, so each body is one probe of the texts' key: a join on
# ``(ref ->> 'text_id')::uuid`` is not leakproof, so the tenant policy on texts would go first and the join would read
# every text of the organization.
ENTRIES_ABOUT: Final = (
    "SELECT a.id, a.type, a.subject_type, a.subject_id, a.project_id, a.on_behalf_member_id, a.trust, a.payload, "
    "a.recorded_at, a.member_id, (SELECT coalesce(jsonb_agg("
    "jsonb_build_object('field', r.field, 'text_id', r.text_id, 'body', "
    "CASE WHEN x.erased_at IS NULL THEN x.body END) ORDER BY r.ord), '[]'::jsonb) "
    "FROM ROWS FROM (jsonb_to_recordset(a.text_refs) AS (field text, text_id uuid)) WITH ORDINALITY "
    "AS r (field, text_id, ord) LEFT JOIN baton.texts x ON x.org_id = :org_id AND x.id = r.text_id) AS texts FROM ("
    "SELECT e.id, e.type, e.subject_type, e.subject_id, e.project_id, e.on_behalf_member_id, e.trust, e.payload, "
    "e.recorded_at, e.member_id, e.text_refs FROM baton.journal_entries e "
    "WHERE e.org_id = :org_id AND e.subject_type = 'member' AND e.subject_id = :member_text "
    "AND e.member_id IS DISTINCT FROM :member_id AND e.on_behalf_member_id IS DISTINCT FROM :member_id "
    "AND (e.payload ->> 'member') IS DISTINCT FROM :member_text "
    "UNION ALL SELECT p.id, p.type, p.subject_type, p.subject_id, p.project_id, p.on_behalf_member_id, p.trust, "
    "p.payload, p.recorded_at, p.member_id, p.text_refs "
    "FROM baton.baton_member_payload_entries(:member_id) p WHERE p.type <> 'sign_in.refused'"
    ") a ORDER BY a.recorded_at, a.id"
)


@repository
class SessionRecords(_Source):
    category = "sessions"
    statements = (
        (
            "session",
            "ses",
            f"{SESSION_COLUMNS} WHERE s.org_id = :org_id AND s.member_id = :member_id "
            f"UNION ALL {SESSION_COLUMNS} WHERE s.org_id = :org_id AND s.on_behalf_member_id = :member_id "
            "AND s.member_id IS DISTINCT FROM :member_id ORDER BY started_at, id",
        ),
    )


@repository
class CoordinationRecords(_Source):
    category = "coordination"
    statements = (
        (
            "claim",
            "clm",
            "SELECT c.id, c.kind, c.scope, c.mode, c.state, c.project_id, c.holder_session_id AS session_id, "
            "c.item_id, c.reason_text_id, c.requested_at, c.granted_at FROM baton.claims c "
            "WHERE c.org_id = :org_id AND c.holder_member_id = :member_id ORDER BY c.requested_at, c.id",
        ),
        (
            "journal_entry",
            "jre",
            f"{ENTRY_COLUMNS} WHERE e.org_id = :org_id AND e.member_id = :member_id "
            f"UNION ALL {ENTRY_COLUMNS} WHERE e.org_id = :org_id AND e.on_behalf_member_id = :member_id "
            "AND e.member_id IS DISTINCT FROM :member_id ORDER BY recorded_at, id",
        ),
        ("journal_entry_about", "jre", ENTRIES_ABOUT),
    )

    def kept(self, kind: str, record: Record, bound: Mapping[str, Any]) -> Record | None:
        if kind == "journal_entry_about":
            record["texts"] = _text_ids(record["texts"])
        return record


@repository
class AccountingRecords(_Source):
    category = "accounting"
    statements = (
        (
            "active_interval",
            None,
            "SELECT i.id, i.session_id, i.agent_id, i.project_id, i.item_id, i.activity_id, i.step_id, "
            "lower(i.period) AS started_at, upper(i.period) AS ended_at FROM baton.active_intervals i "
            "WHERE i.org_id = :org_id AND i.member_id = :member_id ORDER BY lower(i.period), i.id",
        ),
    )


# Each mention of her as a person (never of a team) with its source's project and the source's current texts that
# hold it: a comment's text, an item's description, a plan's latest revision, the project note's sections, a
# handoff's context. The texts are withheld (the article 15(4) mitigation), and never read, when the first of these
# applies when the copy is generated (D718): ``source_missing``, the source is gone (each branch reads ``found``);
# ``project_access``, she is not an active member, or she reads none of the projects that decide who reads the
# source: its project, or, for an item or a plan with no project, the projects that are its initiative's members now
# (getInitiative). An item with a project follows its project even when it names an initiative, and a comment
# follows its item. She reads a project by the rule the API applies (portfolio's ``project_role``): she is an admin or
# an auditor, holds any role in the owning team or a grant on the project, or the project is open to the
# organization. ``parties_only``, a handoff she is not a party to: its sender, the member who decided it, its
# receiving member, or a member, not a viewer, of its receiving team (HandoffService's ``_party``), with no exception
# for an admin or an auditor, whose journaled read of another member's handoff the copy never uses. The source's id is
# read as ``mentioned_in``, so the column map's ``source_id`` (a source of work) does not apply to it.
MENTIONS: Final = (
    "SELECT n.source_type, n.source_id AS mentioned_in, s.project_id, n.created_at, CASE WHEN v.withheld IS NULL "
    "THEN (SELECT coalesce(jsonb_agg(jsonb_build_object('text_id', x.id, 'field', x.field, 'body', "
    "CASE WHEN x.erased_at IS NULL THEN x.body END) ORDER BY t.ord), '[]'::jsonb) FROM unnest(s.text_ids) "
    "WITH ORDINALITY AS t (id, ord) JOIN baton.texts x ON x.org_id = n.org_id AND x.id = t.id) END AS source_texts, "
    "v.withheld FROM baton.mentions n LEFT JOIN baton.members me ON me.org_id = n.org_id AND me.id = n.member_id "
    "LEFT JOIN LATERAL ("
    "SELECT true AS found, w.project_id, w.initiative_id, NULL::boolean AS party, ARRAY[c.text_id] AS text_ids "
    "FROM baton.comments c JOIN baton.work_items w ON w.org_id = c.org_id AND w.id = c.item_id "
    "WHERE n.source_type = 'comment' AND c.org_id = n.org_id AND c.id = n.source_id "
    "UNION ALL SELECT true, w.project_id, w.initiative_id, NULL, ARRAY(SELECT d.value::uuid "
    "FROM jsonb_each_text(w.description) AS d ORDER BY d.key) FROM baton.work_items w "
    "WHERE n.source_type = 'item' AND w.org_id = n.org_id AND w.id = n.source_id "
    "UNION ALL SELECT true, p.project_id, p.initiative_id, NULL, ARRAY(SELECT r.body_text_id "
    "FROM baton.plan_revisions r WHERE r.org_id = p.org_id AND r.plan_id = p.id ORDER BY r.version DESC LIMIT 1) "
    "FROM baton.plans p WHERE n.source_type = 'plan_revision' AND p.org_id = n.org_id AND p.id = n.source_id "
    "UNION ALL SELECT true, n.source_id, NULL::uuid, NULL, ARRAY(SELECT ns.text_id FROM baton.note_sections ns "
    "WHERE ns.org_id = n.org_id AND ns.project_id = n.source_id ORDER BY ns.section) "
    "WHERE n.source_type = 'note_section' AND EXISTS (SELECT 1 FROM baton.projects pr WHERE pr.org_id = n.org_id "
    "AND pr.id = n.source_id) "
    "UNION ALL SELECT true, h.project_id, NULL::uuid, coalesce(h.sender_member_id = n.member_id "
    "OR h.decided_by_member_id = n.member_id OR (h.receiver_kind <> 'team' AND h.receiver_member_id = n.member_id) "
    "OR (h.receiver_kind = 'team' AND EXISTS (SELECT 1 FROM baton.team_members tm WHERE tm.org_id = h.org_id "
    "AND tm.team_id = h.receiver_team_id AND tm.member_id = n.member_id AND tm.role <> 'viewer')), false), "
    "ARRAY(SELECT d.value::uuid FROM jsonb_each_text(h.context) AS d ORDER BY d.key) FROM baton.handoffs h "
    "WHERE n.source_type = 'handoff' AND h.org_id = n.org_id AND h.id = n.source_id"
    ") s ON true CROSS JOIN LATERAL (SELECT CASE WHEN s.found IS NULL THEN 'source_missing' "
    "WHEN me.status IS DISTINCT FROM 'active' THEN 'project_access' "
    "WHEN (s.project_id IS NOT NULL OR s.initiative_id IS NOT NULL) AND NOT EXISTS (SELECT 1 FROM ("
    "SELECT s.project_id AS id WHERE s.project_id IS NOT NULL UNION ALL SELECT ip.project_id "
    "FROM baton.initiative_projects ip WHERE s.project_id IS NULL AND ip.org_id = :org_id "
    "AND ip.initiative_id = s.initiative_id AND ip.left_at IS NULL) d JOIN baton.projects p ON p.org_id = :org_id "
    "AND p.id = d.id WHERE me.org_role IN ('admin', 'auditor') OR p.visibility = 'organization' "
    "OR EXISTS (SELECT 1 FROM baton.team_members tm WHERE tm.org_id = p.org_id AND tm.team_id = p.team_id "
    "AND tm.member_id = me.id) OR EXISTS (SELECT 1 FROM baton.project_grants g WHERE g.org_id = p.org_id "
    "AND g.project_id = p.id AND g.member_id = me.id)) THEN 'project_access' "
    "WHEN s.party IS FALSE THEN 'parties_only' END AS withheld) v "
    "WHERE n.org_id = :org_id AND n.member_id = :member_id ORDER BY n.created_at, n.id"
)


@repository
class TextRecords(_Source):
    category = "texts"
    statements = (
        (
            "text",
            "txt",
            "SELECT x.id, x.field, x.body, x.redactions, x.created_at, x.erased_at FROM baton.texts x "
            "WHERE x.org_id = :org_id AND x.author_member_id = :member_id ORDER BY x.created_at, x.id",
        ),
        ("mention", None, MENTIONS),
    )

    def kept(self, kind: str, record: Record, bound: Mapping[str, Any]) -> Record | None:
        if kind != "mention":
            return record
        source = uuid.UUID(str(record.pop("mentioned_in")))
        record["source_id"] = encode(MENTION_SOURCE_PREFIX[record["source_type"]], source)
        record["source_texts"] = _text_ids(record["source_texts"])
        return record


@repository
class InboxRecords(_Source):
    """Her inbox items, each with the reason a person gave for the reassignment, break or handoff it tells her of
    (D719): its text_id and body, a body null once erased, whoever wrote it; read on the reason's typed column, one
    probe of the texts' key per item."""

    category = "inbox"
    statements = (
        (
            "inbox_item",
            "inb",
            "SELECT b.id, b.kind, b.ref_type, b.ref_id, b.project_id, b.summary, b.created_at, b.done_at, "
            "CASE WHEN b.reason_text_id IS NOT NULL THEN jsonb_build_object('text_id', b.reason_text_id, 'body', "
            "(SELECT CASE WHEN x.erased_at IS NULL THEN x.body END FROM baton.texts x WHERE x.org_id = :org_id "
            "AND x.id = b.reason_text_id)) END AS reason FROM baton.inbox_items b "
            "WHERE b.org_id = :org_id AND b.member_id = :member_id ORDER BY b.created_at, b.id",
        ),
    )

    def kept(self, kind: str, record: Record, bound: Mapping[str, Any]) -> Record | None:
        reason = record["reason"]
        if reason is not None:
            record["reason"] = {**reason, "text_id": encode("txt", uuid.UUID(reason["text_id"]))}
        return record


@repository
class SignInRecords(_ByEmailKey):
    """The member's sign-in records (D697, D698): this organization's login attempts that name her or whose hint, as
    she typed it, has her email's key (as an invitation's email does), with the console page she was opening without
    its query or fragment (a device's user code rides in it), never their state, nonce, verifier, browser hash or
    broker request; the links that move her sign-in and those she made as an admin, with the reason the admin wrote;
    the provider tests she ran, with the claims her own sign-in brought; and the refused sign-ins the journal names her
    in, journaled by the system. An attempt with no organization yet belongs to none, so no export holds it."""

    category = "sign_in_records"
    statements = (
        (
            "login_attempt",
            None,
            "SELECT a.purpose, a.organization_slug, a.provider_id, "
            "CASE WHEN a.purpose = 'test' THEN a.target_id END AS provider_test_id, "
            "CASE WHEN a.purpose = 'link' THEN a.target_id END AS identity_link_id, a.login_hint, "
            "regexp_replace(a.return_to, '[?#].*$', '') AS return_to, "
            "a.max_age_seconds, a.created_at, coalesce(a.member_id = :member_id, false) AS names_her "
            "FROM baton.console_login_attempts a WHERE a.org_id = :org_id AND (a.member_id = :member_id "
            "OR lower(btrim(a.login_hint)) = :email_key "
            "OR octet_length(btrim(a.login_hint)) <> char_length(btrim(a.login_hint))) ORDER BY a.created_at, "
            "a.state_hash",
        ),
        (
            "identity_link",
            "lnk",
            "SELECT l.id, l.member_id, l.provider_id, l.state, l.created_by_member_id, l.reason_text_id, "
            "r.body AS reason, l.created_at, l.expires_at, l.used_at, l.identity_id FROM baton.identity_links l "
            "LEFT JOIN baton.texts r ON r.org_id = l.org_id AND r.id = l.reason_text_id WHERE l.org_id = :org_id "
            "AND (l.member_id = :member_id OR l.created_by_member_id = :member_id) ORDER BY l.created_at, l.id",
        ),
        (
            "provider_test",
            "ipt",
            "SELECT t.id, t.provider_id, t.of_settings, t.provider_version, t.state, t.steps, t.arrived, t.would, "
            "t.applied, t.started_at, t.ended_at FROM baton.identity_provider_tests t "
            "WHERE t.org_id = :org_id AND t.started_by_member_id = :member_id ORDER BY t.started_at, t.id",
        ),
        (
            # the journal's sign_in.refused entries whose member is her: only what identifies the refusal
            "refused_sign_in",
            None,
            "SELECT p.id AS entry_id, p.recorded_at, p.payload ->> 'attempt' AS attempt, "
            "p.payload ->> 'purpose' AS purpose, (p.payload ->> 'provider')::uuid AS provider, "
            "p.payload ->> 'reason' AS reason FROM baton.baton_member_payload_entries(:member_id) p "
            "WHERE p.type = 'sign_in.refused' ORDER BY p.recorded_at, p.id",
        ),
    )

    def kept(self, kind: str, record: Record, bound: Mapping[str, Any]) -> Record | None:
        if kind != "login_attempt":
            return record
        names_her = record.pop("names_her")
        return record if names_her or self.has_her_email(record["login_hint"], bound) else None


@repository
class DataRequestRecords(_Source):
    """Her data protection requests (MemberExportDataRequest): the requests about her, the one this copy answers
    included, with a refusal's reason as its author wrote it; never the artifact, its one-time reference's hash or the
    job's lease. A request she asked for or approved about another member is that member's."""

    category = "data_requests"
    statements = (
        (
            "data_request",
            "dsr",
            "SELECT r.id, r.kind, r.state, r.requested_by_member_id AS requested_by, "
            "r.approved_by_member_id AS approved_by, r.due_at, r.completed_at, r.download_until, r.downloaded_at, "
            "r.attempts, r.created_at, CASE WHEN x.erased_at IS NULL THEN x.body END AS refusal_reason "
            "FROM baton.data_requests r LEFT JOIN baton.texts x ON x.org_id = r.org_id AND x.id = r.refusal_text_id "
            "WHERE r.org_id = :org_id AND r.member_id = :member_id ORDER BY r.created_at, r.id",
        ),
    )


# Every record of the work that names her as its object now, one per record and role (D708). An item's and a run
# step's responsible is its assignee column (the assignment rule keeps them one), so no separate assignee row; a run
# step keeps no time it was created or assigned, so its responsible and accountable have none. A role's member is its
# holder and a request's member its addressee (generated columns), whose indexes the reads take. A step's project is
# its run's, read per step on the run's key: as a join, the planner hashed every run of the organization.
NAMED_IN_WORK: Final = (
    "SELECT n.record, n.id, n.project_id, n.role, n.named_at FROM ("
    "SELECT 'item' AS record, w.id, w.project_id, 'responsible' AS role, w.created_at AS named_at "
    "FROM baton.work_items w WHERE w.org_id = :org_id AND w.assignee_member_id = :member_id "
    "UNION ALL SELECT 'item', w.id, w.project_id, 'accountable', w.created_at FROM baton.work_items w "
    "WHERE w.org_id = :org_id AND w.accountable_member_id = :member_id "
    "UNION ALL SELECT 'item', r.item_id, w.project_id, r.role, r.created_at FROM baton.work_item_roles r "
    "JOIN baton.work_items w ON w.org_id = r.org_id AND w.id = r.item_id "
    "WHERE r.org_id = :org_id AND r.holder_id = :member_id AND r.member_id = :member_id "
    "UNION ALL SELECT 'item', v.item_id, w.project_id, 'watcher', v.created_at FROM baton.watchers v "
    "JOIN baton.work_items w ON w.org_id = v.org_id AND w.id = v.item_id "
    "WHERE v.org_id = :org_id AND v.member_id = :member_id "
    "UNION ALL SELECT 'run_step', s.id, (SELECT u.project_id FROM baton.progress_runs u "
    "WHERE u.org_id = s.org_id AND u.id = s.run_id), 'responsible', NULL::timestamptz FROM baton.run_steps s "
    "WHERE s.org_id = :org_id AND s.assignee_member_id = :member_id "
    "UNION ALL SELECT 'run_step', s.id, (SELECT u.project_id FROM baton.progress_runs u "
    "WHERE u.org_id = s.org_id AND u.id = s.run_id), 'accountable', NULL::timestamptz FROM baton.run_steps s "
    "WHERE s.org_id = :org_id AND s.accountable_member_id = :member_id "
    "UNION ALL SELECT 'run_step', r.step_id, (SELECT u.project_id FROM baton.progress_runs u "
    "WHERE u.org_id = s.org_id AND u.id = s.run_id), r.role, r.created_at FROM baton.run_step_roles r "
    "JOIN baton.run_steps s ON s.org_id = r.org_id AND s.id = r.step_id "
    "WHERE r.org_id = :org_id AND r.holder_id = :member_id AND r.member_id = :member_id "
    "UNION ALL SELECT 'handoff', h.id, h.project_id, 'receiver', h.created_at FROM baton.handoffs h "
    "WHERE h.org_id = :org_id AND h.receiver_member_id = :member_id "
    "UNION ALL SELECT 'request', q.id, q.project_id, 'receiver', q.created_at FROM baton.requests q "
    "WHERE q.org_id = :org_id AND q.addressee_id = :member_id AND q.to_member_id = :member_id "
    "UNION ALL SELECT 'decision', d.id, d.project_id, 'addressee', d.created_at FROM baton.decisions d "
    "WHERE d.org_id = :org_id AND d.addressee_member_id = :member_id "
    "UNION ALL SELECT 'plan', p.id, p.project_id, 'owner', p.created_at FROM baton.plans p "
    "WHERE p.org_id = :org_id AND p.owner_member_id = :member_id "
    "UNION ALL SELECT 'plan', p.id, p.project_id, 'default_accountable', p.created_at FROM baton.plans p "
    "WHERE p.org_id = :org_id AND p.default_accountable_member_id = :member_id "
    "UNION ALL SELECT 'progress_run', u.id, u.project_id, 'owner', u.started_at FROM baton.progress_runs u "
    "WHERE u.org_id = :org_id AND u.owner_member_id = :member_id "
    "UNION ALL SELECT 'progress_run', u.id, u.project_id, 'ended_by', u.ended_at FROM baton.progress_runs u "
    "WHERE u.org_id = :org_id AND u.ended_by_member_id = :member_id "
    "UNION ALL SELECT 'workstream', i.initiative_id, i.project_id, 'owner', i.joined_at "
    "FROM baton.initiative_projects i WHERE i.org_id = :org_id AND i.workstream_owner_member_id = :member_id "
    "UNION ALL SELECT 'lesson', l.id, l.project_id, 'confirmed_by', l.confirmed_at FROM baton.lessons l "
    "WHERE l.org_id = :org_id AND l.confirmed_by_member_id = :member_id"
    ') n ORDER BY n.record COLLATE "C", n.id, n.role COLLATE "C", n.project_id'
)


@repository
class NamedInWorkRecords(_Source):
    """The work that names her as its object (MemberExportNamedRecord): a reference to each record and her role on
    it, never its title, text or other people's data. A role she held and lost is in the journal."""

    category = "named_in_work"
    statements = (("named_record", None, NAMED_IN_WORK),)

    def kept(self, kind: str, record: Record, bound: Mapping[str, Any]) -> Record | None:
        record["id"] = encode(NAMED_RECORD_PREFIX[record["record"]], uuid.UUID(str(record["id"])))
        return record


IMPORTS: Final = (
    "SELECT m.id, m.source_system, m.source_ref, m.state, m.started_by_member_id, m.identity_map, m.created_at, "
    "m.completed_at FROM baton.imports m WHERE m.org_id = :org_id AND (m.started_by_member_id = :member_id "
    "OR EXISTS (SELECT 1 FROM jsonb_each(m.identity_map) AS e (identity, target) "
    "WHERE e.target ->> 'member' = :member)) ORDER BY m.created_at, m.id"
)


@repository
class ImportedRecords(Repository[DataRequestModel, tuple[uuid.UUID, uuid.UUID]], PersonalDataSource):
    """The imports the member started or whose identity map names them, with the ``user@machine`` identities
    mapped to them (not the rest of the map, which names other people)."""

    category = "imported"

    async def records(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[Record]:
        member = encode("mbr", member_id)
        rows = await self._require_session().execute(
            text(IMPORTS), {"org_id": org_id, "member_id": member_id, "member": member}
        )
        found: list[Record] = []
        for row in rows.mappings():
            identity_map: Mapping[str, Any] = row["identity_map"] or {}
            mine = sorted(
                identity
                for identity, target in identity_map.items()
                if isinstance(target, Mapping) and target.get("member") == member
            )
            kept = {name: value for name, value in row.items() if name != "identity_map"}
            found.append({**record_of(kept, "imp"), "identities": mine})
        return found


PROFILE: Final = (
    "SELECT m.id, m.kind, m.status, m.org_role, m.display_name, m.email, m.time_zone, m.capacity, "
    "m.placeholder_identity, m.created_at, m.version FROM baton.members m "
    "WHERE m.org_id = :org_id AND m.id = :member_id"
)
CAPABILITIES: Final = (
    "SELECT c.capability FROM baton.member_capabilities c WHERE c.org_id = :org_id AND c.member_id = :member_id "
    "ORDER BY c.capability"
)
TEAMS: Final = (
    "SELECT t.id, t.name, tm.role, tm.added_at FROM baton.team_members tm "
    "JOIN baton.teams t ON t.org_id = tm.org_id AND t.id = tm.team_id "
    "WHERE tm.org_id = :org_id AND tm.member_id = :member_id ORDER BY t.name, t.id"
)
HOST_KINDS: Final = (
    "SELECT a.host_kind FROM baton.agents a WHERE a.org_id = :org_id AND a.member_id = :member_id "
    "UNION SELECT s.host_kind FROM baton.sessions s WHERE s.org_id = :org_id AND s.member_id = :member_id"
)


# The export's snapshot: a statement may run as long as the journal export's (data-model.md, "Units of work"), and the
# whole unit as long as the domain allows, which the job's lease on the export outlasts.
EXPORT_STATEMENT_TIMEOUT = "120s"
EXPORT_TRANSACTION_TIMEOUT = f"{int(EXPORT_SNAPSHOT_LIMIT.total_seconds())}s"


@repository
class SqlExportReads(Repository[DataRequestModel, tuple[uuid.UUID, uuid.UUID]], ExportReads):
    async def lift_timeouts(self) -> None:
        """On PostgreSQL 17 a new ``transaction_timeout`` arms the timer only when none runs, so the role default's
        timer, armed when the unit began, would keep its deadline: ``'0'`` stops it first, then the export's limit
        arms a new one from this moment."""
        session = self._require_session()
        await session.execute(
            text(
                "SELECT set_config('statement_timeout', :statement, true), set_config('transaction_timeout', '0', true)"
            ),
            {"statement": EXPORT_STATEMENT_TIMEOUT},
        )
        await session.execute(
            text("SELECT set_config('transaction_timeout', :transaction, true)"),
            {"transaction": EXPORT_TRANSACTION_TIMEOUT},
        )


@repository
class SqlMemberProfiles(Repository[DataRequestModel, tuple[uuid.UUID, uuid.UUID]], MemberProfiles):
    async def profile(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Record | None:
        session = self._require_session()
        params = {"org_id": org_id, "member_id": member_id}
        row = (await session.execute(text(PROFILE), params)).mappings().first()
        if row is None:
            return None
        teams = [
            {
                "team": {"id": encode("team", team["id"]), "name": team["name"]},
                "role": team["role"],
                "added_at": team["added_at"],
            }
            for team in (await session.execute(text(TEAMS), params)).mappings()
        ]
        return {
            "id": encode("mbr", row["id"]),
            "kind": row["kind"],
            "status": row["status"],
            "org_role": row["org_role"],
            "display_name": row["display_name"],
            "email": row["email"],
            "time_zone": row["time_zone"],
            "capacity": row["capacity"],
            "capabilities": list(await session.scalars(text(CAPABILITIES), params)),
            "teams": teams,
            "placeholder_identity": row["placeholder_identity"],
            "created_at": row["created_at"],
            "version": row["version"],
        }

    async def host_kinds(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[str]:
        rows = await self._require_session().scalars(text(HOST_KINDS), {"org_id": org_id, "member_id": member_id})
        return frozenset(str(kind) for kind in rows)
