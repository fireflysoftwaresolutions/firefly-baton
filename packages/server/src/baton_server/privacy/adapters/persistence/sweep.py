"""What an erasure removes outside identity and the journal, on PostgreSQL (data-model.md, "Retention, partitions
and erasure"), in the erasure's unit:

- the search documents the member wrote (``search_documents.author_member_id``: their text would stay searchable);
- the idempotency rows of the member's tokens and console sessions (stored answers can hold their name);
- the replay counts of the member's devices (``replay_counts``): a device id makes them pseudonymous personal data;
- in every import whose identity map names the member, the ``user@machine`` identities mapped to them become the
  pseudonym, as keys of the map and wherever the report names them: chain breaks' files, problem lines, and the chain
  names of its private state; so does the identity of each import placeholder merged into her (R32.3), in every
  import whose report names it;
- in every member's inbox, done or not, each name the member had, now or in an earlier version of her record,
  becomes the pseudonym wherever baton worded it into a summary ("Lea Park broke your claim on …", "DOC-3 is no
  longer yours, changed by Lea Park"): a summary keeps words, not the ids it was written from, so the name identity
  erased stays there otherwise; so does each name a device of hers had, right after her name there ("Lea Park's
  device Lea's MacBook Pro"), and anywhere in an item about that device ("baton revoked the tokens of your device
  Lea's MacBook Pro"), which becomes the device's pseudonym;
- the texts other people wrote on records about the member (D707, D715, D719), which the erasure of her own texts by
  author does not reach: the reasons on her data requests (an admin's ask on her behalf, an approval, a refusal) and
  their copies on her notices of them; the reasons of her project grants, in every version and in the entries that
  set or removed them; every text of the journal entries about her that her export holds (whose subject is her member
  record, such as an unlinked identity or a read of her history, or whose payload names her, such as a team removal);
  the reason of any other notice of hers that no other member's notice carries; and the summary of every person
  confirmation whose path names her, a change another member confirmed to her record, which names her by name (a
  summary also names the members its body sets, which the row does not keep: those go with the row a day after it
  expires). Each loses its body and salt (``erased_at`` set, the commitment kept, so the entries and their chain still
  verify), found on ``texts_pkey`` by the records' ids. Reasons on shared work, a team fan-out's one reason, and a
  reason one write gave an entry about her and an entry about someone else stay with their authors, as the processing
  notice says.

Search documents, idempotency rows, replay counts, imports and inbox items keep no history, so nothing else holds
their old values; a grant's earlier versions are read from ``project_grants_history``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection, Mapping
from typing import Any, Final

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from baton_protocol.ids import encode
from baton_server.privacy.adapters.persistence.models import DataRequestModel
from baton_server.privacy.application.bindings import REF_TYPE
from baton_server.privacy.application.ports import ErasureSweep, Swept
from baton_server.shared.kernel.text import NAME_LIMIT, sanitize_inline

SEARCH: Final = "DELETE FROM baton.search_documents WHERE org_id = :org_id AND author_member_id = :member_id"
IDEMPOTENCY: Final = (
    "DELETE FROM baton.idempotency_keys k WHERE k.org_id = :org_id AND (k.principal_id = :member_id "
    "OR k.principal_id IN (SELECT t.id FROM baton.tokens t WHERE t.org_id = :org_id "
    "AND t.subject_member_id = :member_id) "
    "OR k.principal_id IN (SELECT c.id FROM baton.console_sessions c WHERE c.org_id = :org_id "
    "AND c.member_id = :member_id))"
)
# her devices' replay counts, on replay_counts_pkey by the organization and each device: a device id makes a count
# pseudonymous personal data, so it goes with her rather than with the hourly cleanup of the days before yesterday
REPLAY_COUNTS: Final = (
    "DELETE FROM baton.replay_counts r WHERE r.org_id = :org_id AND r.device_id IN ("
    "SELECT d.id FROM baton.devices d WHERE d.org_id = :org_id AND d.member_id = :member_id)"
)
OTHERS_TEXTS: Final = (
    "UPDATE baton.texts t SET body = NULL, salt = NULL, erased_at = now() "
    "WHERE t.org_id = :org_id AND t.erased_at IS NULL AND t.id = ANY (ARRAY("
    # her data requests, on data_requests_member_ix: a refusal's reason, and every text their entries carry, each
    # request's entries found on journal_entries_subject_ix
    "SELECT r.refusal_text_id FROM baton.data_requests r WHERE r.org_id = :org_id AND r.member_id = :member_id "
    "AND r.refusal_text_id IS NOT NULL "
    "UNION ALL SELECT (x.ref ->> 'text_id')::uuid FROM baton.journal_entries e "
    "CROSS JOIN LATERAL jsonb_array_elements(e.text_refs) AS x (ref) WHERE e.org_id = :org_id "
    "AND e.subject_type = 'data_request' AND e.subject_id = ANY (ARRAY(SELECT r.id::text FROM baton.data_requests r "
    "WHERE r.org_id = :org_id AND r.member_id = :member_id)) "
    # the copies on her notices of them, in her range of inbox_items_member_ix, and the reason of any other notice of
    # hers that no other member's notice carries (D719): a team fan-out stores one text for all, which stays
    "UNION ALL SELECT b.reason_text_id FROM baton.inbox_items b WHERE b.org_id = :org_id "
    "AND b.member_id = :member_id AND b.reason_text_id IS NOT NULL AND (b.ref_type = :ref_type OR NOT EXISTS ("
    "SELECT 1 FROM baton.inbox_items o WHERE o.org_id = b.org_id AND o.reason_text_id = b.reason_text_id "
    "AND o.member_id <> b.member_id)) "
    # her project grants, now and in every earlier version, and the entries that set or removed them (a revocation's
    # reason is only there)
    "UNION ALL SELECT g.reason_text_id FROM baton.project_grants g WHERE g.org_id = :org_id "
    "AND g.member_id = :member_id AND g.reason_text_id IS NOT NULL "
    "UNION ALL SELECT h.reason_text_id FROM baton.project_grants_history h WHERE h.org_id = :org_id "
    "AND h.member_id = :member_id AND h.reason_text_id IS NOT NULL "
    "UNION ALL SELECT (x.ref ->> 'text_id')::uuid FROM baton.journal_entries e "
    "CROSS JOIN LATERAL jsonb_array_elements(e.text_refs) AS x (ref) WHERE e.org_id = :org_id "
    "AND e.type IN ('project.grant_set', 'project.grant_removed') AND (e.payload ->> 'member') = :member_text "
    # every text of the entries about her that the export hands her (D715, D719): whose subject is her member record
    # (an unlinked identity, a read of her history), on journal_entries_subject_ix, and whose payload names her (a
    # team removal, a role change), through baton_member_payload_entries on its index; unless the write that recorded
    # the entry gave the same text to an entry about someone else (one reason for Ana's and Ben's removal): a write's
    # entries share its time, so they are probed per text on journal_entries_time_ix, in the one partition of that time
    "UNION ALL SELECT (x.ref ->> 'text_id')::uuid FROM baton.journal_entries e "
    "CROSS JOIN LATERAL jsonb_array_elements(e.text_refs) AS x (ref) "
    "LEFT JOIN LATERAL (SELECT true AS shared FROM baton.journal_entries o WHERE o.org_id = :org_id "
    "AND o.recorded_at = e.recorded_at "
    "AND o.text_refs @> jsonb_build_array(jsonb_build_object('text_id', x.ref ->> 'text_id')) "
    "AND NOT ((o.subject_type = 'member' AND o.subject_id = :member_text) "
    "OR coalesce(o.payload ->> 'member' = :member_text, false)) LIMIT 1) s ON true "
    "WHERE e.org_id = :org_id AND e.subject_type = 'member' AND e.subject_id = :member_text AND s.shared IS NULL "
    "UNION ALL SELECT (x.ref ->> 'text_id')::uuid FROM baton.baton_member_payload_entries(:member_id) p "
    "CROSS JOIN LATERAL jsonb_array_elements(p.text_refs) AS x (ref) "
    "LEFT JOIN LATERAL (SELECT true AS shared FROM baton.journal_entries o WHERE o.org_id = :org_id "
    "AND o.recorded_at = p.recorded_at "
    "AND o.text_refs @> jsonb_build_array(jsonb_build_object('text_id', x.ref ->> 'text_id')) "
    "AND NOT ((o.subject_type = 'member' AND o.subject_id = :member_text) "
    "OR coalesce(o.payload ->> 'member' = :member_text, false)) LIMIT 1) s ON true "
    "WHERE s.shared IS NULL "
    # the summaries of the person confirmations whose path names her (another member's change to her record): each
    # summary names her by her name; the confirmations of a day and a few minutes, on the organization's range
    "UNION ALL SELECT c.summary_text_id FROM baton.person_confirmations c WHERE c.org_id = :org_id "
    "AND strpos(c.path, :member_typeid) > 0))"
)
# The imports whose map names her, or whose report names the identity of a placeholder merged into her (a map names
# only a person, so a placeholder's identity is one the import's records named and its map left out), on the
# organization's range of imports_pkey.
NAMING: Final = text(
    "SELECT m.id, m.identity_map, m.report FROM baton.imports m WHERE m.org_id = :org_id AND (EXISTS "
    "(SELECT 1 FROM jsonb_each(m.identity_map) AS e (identity, target) WHERE e.target ->> 'member' = :member) "
    "OR coalesce(m.report -> '_state' -> 'applied_identities', '[]'::jsonb) ?| CAST(:merged AS text[])) "
    "ORDER BY m.id FOR UPDATE"
)
# The identity of each placeholder merged into her, on the organization's range of members_pkey: a placeholder keeps
# the identity it was made for until its erasure, which rewrites its history too.
MERGED: Final = text(
    "SELECT m.placeholder_identity FROM baton.members m WHERE m.org_id = :org_id "
    "AND m.merged_into_member_id = :member_id AND m.placeholder_identity IS NOT NULL ORDER BY 1"
)
# Every name she had, now and in each version of her history (one probe of members_history_pkey per partition): the
# history version that holds a name lasts at least until the summaries worded with it were written, and both follow
# the journal's retention, so every summary still kept has its name here.
NAMES: Final = text(
    "SELECT m.display_name FROM baton.members m WHERE m.org_id = :org_id AND m.id = :member_id "
    "UNION SELECT h.display_name FROM baton.members_history h WHERE h.org_id = :org_id AND h.id = :member_id "
    "ORDER BY 1"
)
# Every name each of her devices had, now and in each version of its history: her devices on the organization's range
# of devices_pkey (a revoked or lost device too, which devices_member_ix leaves out), their versions on
# devices_history_member_id_ix.
DEVICE_NAMES: Final = text(
    "SELECT d.id, d.name FROM baton.devices d WHERE d.org_id = :org_id AND d.member_id = :member_id "
    "UNION SELECT h.id, h.name FROM baton.devices_history h WHERE h.org_id = :org_id AND h.member_id = :member_id "
    "ORDER BY 1, 2"
)
# The pseudonym identity gave each of those devices, on devices_pkey.
DEVICE_PSEUDONYMS: Final = text(
    "SELECT d.id, d.name FROM baton.devices d WHERE d.org_id = :org_id AND d.id = ANY (CAST(:ids AS uuid[]))"
)
# The rewritten map raises the import's version, so an updateImport based on the map before the erasure answers 412
# and cannot put an erased identity back (data-model.md, imports.version).
# Every inbox item whose summary holds one of the names, any member's, done or not, and every item about one of her
# devices, which words that device's name alone ("baton revoked the tokens of your device Lea's MacBook Pro: …"): an
# erasure reads the organization's range of inbox_items_pkey once (a summary keeps words, so no index finds a name in
# it).
WORDED: Final = text(
    "SELECT i.id, i.summary, CASE WHEN i.ref_type = 'device' THEN i.ref_id END AS device FROM baton.inbox_items i "
    "WHERE i.org_id = :org_id AND (EXISTS (SELECT 1 FROM unnest(CAST(:names AS text[])) AS n (name) "
    "WHERE strpos(i.summary, n.name) > 0) OR (i.ref_type = 'device' AND i.ref_id = ANY (CAST(:devices AS text[])))) "
    "ORDER BY i.id FOR UPDATE"
)
# The other members' names, as they are now, on the organization's range of members_pkey: a summary that words one of
# them is about that member, though a name of hers stands inside it.
OTHERS: Final = text(
    "SELECT m.display_name FROM baton.members m WHERE m.org_id = :org_id AND m.id <> :member_id ORDER BY m.id"
)
REWORD: Final = "UPDATE baton.inbox_items SET summary = :summary WHERE org_id = :org_id AND id = :id"
SUMMARY_LIMIT: Final = 300
"""``inbox_items.summary``'s length check: a pseudonym longer than the name it replaces cuts the end."""
CUTS: Final = (NAME_LIMIT, 60, NAME_LIMIT // 2, NAME_LIMIT // 4)
"""The lengths a template's slot cuts a name to in a stored summary: a slot's 80 characters, the 60 of a watched
save's holder line, and the half and the quarter a handoff's released notice cuts the owner's name to when the claims
it names need the room."""
IMPORTED_DEVICE_NAME: Final = 80
"""An import names the device it makes for a mapped identity with the map's device name, its spaces collapsed and cut
to the devices.name limit."""
REWRITE: Final = text(
    "UPDATE baton.imports SET identity_map = :identity_map, report = :report, version = version + 1 "
    "WHERE org_id = :org_id AND id = :id"
).bindparams(bindparam("identity_map", type_=JSONB), bindparam("report", type_=JSONB))


def replaced(value: Any, identities: Collection[str], pseudonym: str) -> Any:
    """``value`` with each of ``identities`` replaced by ``pseudonym`` in every string and every key, wherever it
    stands whole: a whole value or key (the map), an audit file's folder (``audit/<user@machine>/2026-11.jsonl`` of a
    chain break), a chain name's machine (``<user@machine>/2026-11``, the private state's keys) and a word of a
    problem line. Never inside a longer identity or host name: ``ana@mbp`` stays in ``ana@mbp2`` and
    ``ana@mbp.local``."""
    if not identities:
        return value
    return _rewritten(value, _whole(identities), pseudonym)


_BEFORE: Final = r"(?<![\w.@-])"
_AFTER: Final = r"(?![\w@-]|\.[\w-])"


def _whole(spelled: Collection[str]) -> re.Pattern[str]:
    """Any of ``spelled`` where it stands whole: not inside a longer word, identity or host name."""
    return re.compile(rf"{_BEFORE}(?:{_alternatives(spelled)}){_AFTER}")


def _alternatives(spelled: Collection[str]) -> str:
    return "|".join(re.escape(form) for form in spelled)


def _rewritten(value: Any, whole: re.Pattern[str], pseudonym: str) -> Any:
    if isinstance(value, str):
        return whole.sub(lambda _: pseudonym, value)
    if isinstance(value, Mapping):
        return {_rewritten(key, whole, pseudonym): _rewritten(item, whole, pseudonym) for key, item in value.items()}
    if isinstance(value, list):
        return [_rewritten(item, whole, pseudonym) for item in value]
    return value


def spellings(names: Collection[str]) -> list[str]:
    """Each way baton may have written one of ``names`` into a summary, a longer spelling before one it starts with:
    as written, and as a template's slot cleaned it and cut it to each of ``CUTS``."""
    forms = {
        form
        for name in names
        if name.strip()
        for form in (name, *(sanitize_inline(name, limit) for limit in CUTS))
        if form.strip()
    }
    return _longest_first(forms)


def _longest_first(forms: Collection[str]) -> list[str]:
    return sorted(forms, key=lambda form: (-len(form), form))


def reworded(
    summary: str,
    names: Collection[str],
    pseudonym: str,
    others: Collection[str] = (),
    devices: Mapping[str, str] | None = None,
) -> str:
    """``summary`` with each spelling of ``names`` (``spellings``) replaced by ``pseudonym`` wherever it stands
    whole, except where it is part of a longer spelling of ``others``, the other members' names, that stands whole
    there:
    with Ana erased, "Ana" stays in "Ana Ruiz broke your claim" and in "Lucia Ana's handoff" while Ana Ruiz and Lucia
    Ana are other members. A name of hers that another member has whole is rewritten: the summary cannot say which of
    them it meant.

    ``devices`` maps each name her devices had to that device's pseudonym. A spelling of one becomes the pseudonym
    where a template wrote it, right after her name ("Lea Park's device Lea's MacBook Pro", "Lea Park's session on
    studio laptop"), and nowhere else: a device name such as "macOS device 2" is also another member's device's."""
    spelled = spellings(names)
    if not spelled:
        return summary
    longer = [other for other in spellings(others) if any(len(other) > len(form) and form in other for form in spelled)]
    theirs = [found.span() for other in longer for found in _whole([other]).finditer(summary)]
    renamed: dict[str, str] = {}
    for name, device in sorted((devices or {}).items()):
        for form in spellings([name]):
            renamed.setdefault(form, device)
    tail = (
        rf"(?:(?P<link>'s (?:device|session on) )(?P<device>{_alternatives(_longest_first(renamed))}){_AFTER})?"
        if renamed
        else ""
    )

    def pseudonymized(found: re.Match[str]) -> str:
        start, end = found.span("name")
        inside = any(begin <= start and end <= stop and stop - begin > end - start for begin, stop in theirs)
        if inside:
            return found.group(0)
        device = found.groupdict().get("device")
        return pseudonym if device is None else f"{pseudonym}{found.group('link')}{renamed[device]}"

    return re.compile(rf"{_BEFORE}(?P<name>{_alternatives(spelled)}){tail}{_AFTER}").sub(pseudonymized, summary)


def devices_renamed(
    identity_map: Mapping[str, Any], identities: Collection[str], devices: Mapping[str, str]
) -> dict[str, Any]:
    """``identity_map`` with the device name of each entry of ``identities`` replaced by the pseudonym of her device
    of that name (``devices``, as written or as the import stored it: spaces collapsed, at most 80 characters), and
    left out when no device of hers had it, such as a machine whose records were never imported."""
    entries: dict[str, Any] = {}
    for identity, target in identity_map.items():
        if identity in identities and isinstance(target, Mapping) and "device_name" in target:
            named = str(target["device_name"])
            device = devices.get(named) or devices.get(" ".join(named.split())[:IMPORTED_DEVICE_NAME])
            target = {key: value for key, value in target.items() if key != "device_name"}
            if device is not None:
                target["device_name"] = device
        entries[identity] = target
    return entries


def mapped_to(identity_map: Mapping[str, Any], member: str) -> set[str]:
    return {
        identity
        for identity, target in identity_map.items()
        if isinstance(target, Mapping) and target.get("member") == member
    }


@repository
class SqlErasureSweep(Repository[DataRequestModel, tuple[uuid.UUID, uuid.UUID]], ErasureSweep):
    async def names(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[str]:
        rows = await self._require_session().execute(NAMES, {"org_id": org_id, "member_id": member_id})
        return [row["display_name"] for row in rows.mappings().all() if row["display_name"]]

    async def device_names(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, list[str]]:
        rows = await self._require_session().execute(DEVICE_NAMES, {"org_id": org_id, "member_id": member_id})
        named: dict[uuid.UUID, list[str]] = {}
        for row in rows.mappings().all():
            if row["name"]:
                named.setdefault(row["id"], []).append(row["name"])
        return named

    async def merged_identities(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[str]:
        rows = await self._require_session().execute(MERGED, {"org_id": org_id, "member_id": member_id})
        return [row["placeholder_identity"] for row in rows.mappings().all()]

    async def sweep(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        pseudonym: str,
        names: Collection[str] = (),
        devices: Mapping[uuid.UUID, Collection[str]] | None = None,
        merged: Collection[str] = (),
    ) -> Swept:
        session = self._require_session()
        params = {"org_id": org_id, "member_id": member_id}
        documents = (await session.execute(text(SEARCH), params)).rowcount  # type: ignore[attr-defined]
        keys = (await session.execute(text(IDEMPOTENCY), params)).rowcount  # type: ignore[attr-defined]
        await session.execute(text(REPLAY_COUNTS), params)
        member = encode("mbr", member_id)
        texts = (
            await session.execute(
                text(OTHERS_TEXTS),
                {**params, "member_text": str(member_id), "member_typeid": member, "ref_type": REF_TYPE},
            )
        ).rowcount  # type: ignore[attr-defined]
        pseudonyms = await self._pseudonyms(org_id, devices)
        had = {device: named for device, named in (devices or {}).items() if device in pseudonyms}
        renamed = {name: pseudonyms[device] for device, named in had.items() for name in named}
        params = {"org_id": org_id, "member": member, "merged": sorted(merged)}
        rows = (await session.execute(NAMING, params)).mappings().all()
        for row in rows:
            identities = mapped_to(row["identity_map"] or {}, member) | set(merged)
            identity_map = replaced(devices_renamed(row["identity_map"], identities, renamed), identities, pseudonym)
            await session.execute(
                REWRITE,
                {
                    "org_id": org_id,
                    "id": row["id"],
                    "identity_map": identity_map,
                    "report": replaced(row["report"], identities, pseudonym),
                },
            )
        about = {encode("dev", device): (named, pseudonyms[device]) for device, named in had.items()}
        summaries = await self._reworded(org_id, member_id, names, pseudonym, renamed, about)
        return Swept(int(documents), int(keys), len(rows), int(texts), summaries)

    async def _pseudonyms(
        self, org_id: uuid.UUID, devices: Mapping[uuid.UUID, Collection[str]] | None
    ) -> dict[uuid.UUID, str]:
        """The pseudonym identity gave each of her devices."""
        if not devices:
            return {}
        params = {"org_id": org_id, "ids": sorted(devices, key=str)}
        rows = (await self._require_session().execute(DEVICE_PSEUDONYMS, params)).mappings()
        return {row["id"]: row["name"] for row in rows}

    async def _reworded(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        names: Collection[str],
        pseudonym: str,
        devices: dict[str, str],
        about: Mapping[str, tuple[Collection[str], str]],
    ) -> int:
        """The inbox summaries that word one of ``names``, as written or as a template's slot cleaned and cut it,
        with the pseudonym in its place unless it is part of another member's name there; and the summaries of the
        items about one of her devices (``about``, by the device's reference), with each name that device had in
        place of the device's pseudonym wherever it stands whole, before her own name, which such a name can hold.
        Answers how many changed."""
        spelled = spellings(names)
        if not spelled and not about:
            return 0
        session = self._require_session()
        params = {"org_id": org_id, "names": spelled, "devices": sorted(about)}
        found = (await session.execute(WORDED, params)).mappings().all()
        if not found:
            return 0
        params = {"org_id": org_id, "member_id": member_id}
        others = [row["display_name"] for row in (await session.execute(OTHERS, params)).mappings().all()]
        changed = 0
        for row in found:
            summary = row["summary"]
            if row["device"] in about:
                had, device = about[row["device"]]
                summary = replaced(summary, spellings(had), device)
            summary = reworded(summary, names, pseudonym, others, devices)[:SUMMARY_LIMIT]
            if summary != row["summary"]:
                await session.execute(text(REWORD), {"org_id": org_id, "id": row["id"], "summary": summary})
                changed += 1
        return changed
