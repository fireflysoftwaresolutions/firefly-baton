"""The repository methods the multipurpose design added for the contexts' owners, on the real schema: corpora and
their versions, document aliases, sources of every kind, note sections of kind other, initiatives by slug, imported
plans by path, item counts by template, handoffs since a time, and the waiting claims of several scopes with the
part and dataset claims they map.

The examples are a research team's corpus of papers, a report library and its sections, and a dataset.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.coordination.domain.claims import ClaimEnforcement
from baton_server.handoffs.adapters.persistence.handoffs import SqlHandoffs
from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.portfolio.adapters.persistence.portfolio import (
    SqlCorpus,
    SqlDocumentAliases,
    SqlInitiatives,
    SqlNotes,
    SqlSources,
)
from baton_server.portfolio.application.ports import CorpusRepository, DocumentAliasRepository
from baton_server.portfolio.domain.corpus import AliasConflict, CorpusEntry, DocumentAlias
from baton_server.portfolio.domain.notes import NoteSection, OtherSection, SectionName
from baton_server.portfolio.domain.sources import PathCase, Provider, Source, SourceKind
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.work.adapters.persistence.work import SqlPlans, SqlWorkItems
from baton_server.work.application.ports import ItemQuery
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
REPOSITORIES = (
    SqlCorpus,
    SqlDocumentAliases,
    SqlSources,
    SqlNotes,
    SqlInitiatives,
    SqlPlans,
    SqlWorkItems,
    SqlHandoffs,
    ClaimRepository,
    TextRepository,
)
corpus, aliases, sources, notes = SqlCorpus(), SqlDocumentAliases(), SqlSources(), SqlNotes()
initiatives, plans, items, handoffs, claims = (
    SqlInitiatives(),
    SqlPlans(),
    SqlWorkItems(),
    SqlHandoffs(),
    ClaimRepository(),
)
texts = TextRepository()


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *REPOSITORIES, pool_size=4) as started:
        yield started


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "multipurpose")


def researcher(org: Any) -> Attribution:
    return Attribution(
        org.id,
        TrustLevel.MCP_CONNECTOR,
        member_id=org.member_id,
        agent_id=org.agent_id,
        device_label=DeviceLabel.CONNECTOR,
    )


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


def test_the_context_binds_the_corpus_and_alias_ports(context: ApplicationContext) -> None:
    assert isinstance(context.get_bean(CorpusRepository), SqlCorpus)
    assert isinstance(context.get_bean(DocumentAliasRepository), SqlDocumentAliases)


async def corpus_source(org: Any) -> Source:
    async def ensure() -> Source:
        return await sources.ensure(
            Source(
                id=uuid.uuid4(),
                org_id=org.id,
                kind=SourceKind.CORPUS,
                normalized_url=f"urn:baton:corpus:pricing-{uuid.uuid4().hex[:8]}",
                display_url="Pricing studies",
                created_at=T0,
                corpus_version=1,
            )
        )

    return await in_unit(settings(org), ensure)


async def test_a_source_keeps_its_kind_provider_and_case(context: ApplicationContext, organization: Any) -> None:
    library = Source(
        id=uuid.uuid4(),
        org_id=organization.id,
        kind=SourceKind.DOCUMENTS,
        normalized_url="sharepoint.example/sites/research/reports",
        display_url="https://sharepoint.example/sites/research/reports",
        created_at=T0,
        provider=Provider.SHAREPOINT,
        path_case=PathCase.INSENSITIVE,
    )
    folder = Source(
        id=uuid.uuid4(),
        org_id=organization.id,
        kind=SourceKind.FOLDER,
        normalized_url="urn:baton:folder:reports-sync",
        display_url="Reports (synced)",
        created_at=T0,
        provider=Provider.LOCAL,
        base_uri="https://sharepoint.example/sites/research/reports",
        base_source_id=library.id,
    )

    async def ensure() -> tuple[Source, Source]:
        return await sources.ensure(library), await sources.ensure(folder)

    stored_library, stored_folder = await in_unit(settings(organization), ensure)
    assert (stored_library.provider, stored_library.path_case) == (Provider.SHAREPOINT, PathCase.INSENSITIVE)
    assert (stored_folder.kind, stored_folder.base_uri, stored_folder.base_source_id) == (
        SourceKind.FOLDER,
        "https://sharepoint.example/sites/research/reports",
        library.id,
    )


async def test_a_corpus_lists_the_entries_of_each_version(context: ApplicationContext, organization: Any) -> None:
    source = await corpus_source(organization)

    async def add(title: str, minute: int) -> CorpusEntry:
        version = await corpus.advance_version(organization.id, source.id)
        entry, _ = CorpusEntry.add(
            id=uuid.uuid4(),
            org_id=organization.id,
            source_id=source.id,
            version=version,
            uri=f"https://papers.example/{title}",
            result_id=None,
            title=title,
            retrieved_at=T0,
            by=researcher(organization),
            now=T0 + dt.timedelta(minutes=minute),
        )
        await corpus.add(entry)
        return entry

    first = await in_unit(settings(organization), lambda: add("price-elasticity", 1))
    second = await in_unit(settings(organization), lambda: add("willingness-to-pay", 2))

    async def remove() -> int:
        version = await corpus.advance_version(organization.id, source.id)
        stored_entry = await corpus.get(organization.id, first.id)
        assert stored_entry is not None
        stored_entry.removed_in_version = version
        await corpus.save(stored_entry)
        return version

    removed_in = await in_unit(settings(organization), remove)

    async def read(version: int) -> list[str]:
        page = await corpus.entries(organization.id, source.id, version, PageRequest(1))
        titles = [entry.title for entry in page.items]
        while page.next_cursor is not None:
            page = await corpus.entries(organization.id, source.id, version, PageRequest.of(1, page.next_cursor))
            titles.extend(entry.title for entry in page.items)
        return titles

    assert (first.added_in_version, second.added_in_version, removed_in) == (2, 3, 4)
    assert await in_unit(settings(organization), lambda: read(2), read_only=True) == ["price-elasticity"]
    assert await in_unit(settings(organization), lambda: read(3), read_only=True) == [
        "price-elasticity",
        "willingness-to-pay",
    ]
    assert await in_unit(settings(organization), lambda: read(4), read_only=True) == ["willingness-to-pay"]
    again = await in_unit(settings(organization), lambda: corpus.get(organization.id, second.id), read_only=True)
    assert again is not None
    assert again.added_by == researcher(organization)


async def test_a_uri_names_one_provider_document_of_a_source(context: ApplicationContext, organization: Any) -> None:
    def alias(provider_id: str, minute: int, uri: str = "sharepoint.example/reports/market.docx") -> DocumentAlias:
        return DocumentAlias(
            id=uuid.uuid4(),
            org_id=organization.id,
            source_id=organization.source_id,
            uri_key=uri,
            provider_id=provider_id,
            reported_by=researcher(organization),
            created_at=T0 + dt.timedelta(minutes=minute),
        )

    first = alias("sharepoint:01MARKET", 2)
    await in_unit(settings(organization), lambda: aliases.add(first))
    await in_unit(
        settings(organization), lambda: aliases.add(alias("sharepoint:01PRICING", 1, "sharepoint.example/p.docx"))
    )
    with pytest.raises(AliasConflict):
        await in_unit(settings(organization), lambda: aliases.add(alias("sharepoint:01OTHER", 3)))

    async def read() -> Any:
        found = await aliases.by_uri(organization.id, organization.source_id, first.uri_key)
        listed = await aliases.list(organization.id, organization.source_id, PageRequest(10))
        return found, [entry.provider_id for entry in listed.items]

    found, listed = await in_unit(settings(organization), read, read_only=True)
    assert found == first
    assert listed == ["sharepoint:01PRICING", "sharepoint:01MARKET"]
    # the same provider document reached through another URI of the source: the oldest pairing answers
    renamed = alias("sharepoint:01MARKET", 5, "sharepoint.example/renamed/market.docx")
    await in_unit(settings(organization), lambda: aliases.add(renamed))
    by_id = await in_unit(
        settings(organization),
        lambda: aliases.by_provider_id(organization.id, [organization.source_id, uuid.uuid4()], "sharepoint:01MARKET"),
        read_only=True,
    )
    elsewhere = await in_unit(
        settings(organization),
        lambda: aliases.by_provider_id(organization.id, [uuid.uuid4()], "sharepoint:01MARKET"),
        read_only=True,
    )
    assert by_id == first
    assert elsewhere is None


async def test_note_sections_of_kind_other_follow_the_four_kinds_by_first_write(
    context: ApplicationContext, organization: Any
) -> None:
    async def write(section: SectionName | OtherSection, body: str, title: str | None = None) -> None:
        await notes.add(
            NoteSection(
                organization.id,
                organization.project_id,
                section,
                await stored(organization, "note", body),
                1,
                T0,
                updated_by=researcher(organization),
                title=title,
            )
        )

    await in_unit(settings(organization), lambda: write(OtherSection("interview-guide"), "Guide", "Interview guide"))
    await in_unit(settings(organization), lambda: write(OtherSection("a-sources"), "Sources", "Sources we trust"))
    await in_unit(settings(organization), lambda: write(SectionName.LINKS, "links"))
    await in_unit(settings(organization), lambda: write(SectionName.PURPOSE, "why"))

    async def read() -> Any:
        return (
            await notes.sections(organization.id, organization.project_id),
            await notes.section(organization.id, organization.project_id, OtherSection("interview-guide")),
        )

    found, guide = await in_unit(settings(organization), read, read_only=True)
    assert [(section.section.value, section.title) for section in found] == [
        ("purpose", None),
        ("links", None),
        ("other-interview-guide", "Interview guide"),
        ("other-a-sources", "Sources we trust"),
    ]
    assert guide is not None
    assert (guide.text.text, guide.title) == ("Guide", "Interview guide")


async def test_an_initiative_is_found_by_its_slug(baton: Any, context: ApplicationContext, organization: Any) -> None:
    initiative = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.initiatives (org_id, id, slug, name) VALUES ($1, $2, 'market-entry', 'Market entry')",
            organization.id,
            initiative,
        )

    async def read() -> Any:
        return await initiatives.get_by_slug(organization.id, "market-entry"), await initiatives.get_by_slug(
            organization.id, "unknown"
        )

    found, missing = await in_unit(settings(organization), read, read_only=True)
    assert found is not None
    assert (found.id, found.name) == (initiative, "Market entry")
    assert missing is None


async def test_an_imported_plan_is_found_by_its_path(
    baton: Any, context: ApplicationContext, organization: Any
) -> None:
    imported, authored = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        body = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'plan', $3, '# Survey design', substring(sha256('s'::bytea) FROM 1 FOR 16), "
            "sha256('c'::bytea))",
            organization.id,
            body,
            organization.member_id,
        )
        for plan, human, is_imported in ((imported, "P-aaaaaaaaaaa", True), (authored, "P-bbbbbbbbbbb", False)):
            await connection.execute(
                "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, path_hint, state, "
                "body_sha256, imported) VALUES ($1, $2, $3, 'spec', $4, 'Survey design', 'plans/survey.md', 'draft', "
                "sha256('body'::bytea), $5)",
                organization.id,
                plan,
                human,
                organization.project_id,
                is_imported,
            )
            await connection.execute(
                "INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed, "
                "reason_text_id, member_id) VALUES ($1, $2, 1, $3, sha256('body'::bytea), true, $3, $4)",
                organization.id,
                plan,
                body,
                organization.member_id,
            )

    async def read() -> Any:
        return await plans.get_imported_by_path(organization.id, "plans/survey.md")

    found = await in_unit(settings(organization), read, read_only=True)
    assert found is not None
    assert found.id == imported


async def test_items_are_counted_by_their_template_version(
    baton: Any, context: ApplicationContext, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        for version in (1, 2):
            await connection.execute(
                "INSERT INTO baton.schema_documents (org_id, ref, namespace, kind, name, version, title, document, "
                "digest) VALUES ($1, $2, 'baton', 'item-type', 'research', $3, 'Research', '{}', sha256('{}'::bytea))",
                organization.id,
                f"baton:item-type/research@{version}",
                version,
            )
        for number, version in enumerate((1, 1, 2)):
            await connection.execute(
                "INSERT INTO baton.work_items (org_id, id, human_id, type, template_ref, fields, project_id, title, "
                "state) VALUES ($1, $2, $3, 'research', $4, $5::jsonb, $6, 'Competitor pricing', 'ready')",
                organization.id,
                uuid.uuid4(),
                f"RS-{number:011d}",
                f"baton:item-type/research@{version}",
                '{"region": "emea"}',
                organization.project_id,
            )

    async def read() -> Any:
        visible = frozenset({organization.project_id})
        one = await items.count_matching(organization.id, ItemQuery(visible, template_ref="baton:item-type/research@1"))
        two = await items.count_matching(organization.id, ItemQuery(visible, template_ref="baton:item-type/research@2"))
        hidden = await items.count_matching(organization.id, ItemQuery(frozenset()))
        found = await items.get_by_human_id(organization.id, "RS-00000000002")
        return one, two, hidden, found

    one, two, hidden, found = await in_unit(settings(organization), read, read_only=True)
    assert (one, two, hidden) == (2, 1, 0)
    assert found is not None
    assert (found.template_ref, found.fields) == (
        "baton:item-type/research@2",
        {"region": "emea"},
    )


async def test_handoffs_since_a_time_are_the_members_newest_first(
    baton: Any, context: ApplicationContext, organization: Any
) -> None:
    since = T0 + dt.timedelta(hours=1)
    other_member = uuid.uuid4()
    rows = {
        "sent before": (T0, None, organization.member_id, other_member),
        "decided after": (T0, since + dt.timedelta(minutes=30), other_member, organization.member_id),
        "sent after": (since + dt.timedelta(minutes=10), None, organization.member_id, other_member),
        "others": (since + dt.timedelta(minutes=20), None, other_member, other_member),
    }
    ids = {name: uuid.uuid4() for name in rows}
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            organization.id,
            other_member,
        )
        for name, (created, decided, sender, receiver) in rows.items():
            await connection.execute(
                "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
                "receiver_member_id, state, context, expires_at, created_at, decided_at, decided_by_member_id, "
                "sender_trust) VALUES ($1, $2, $3, 'member', $4, 'member', $5::uuid, "
                "CASE WHEN $6::timestamptz IS NULL THEN "
                "'proposed' ELSE 'accepted' END, '{}'::jsonb, $7::timestamptz + interval '1 day', $7, $6, "
                "CASE WHEN $6::timestamptz IS NOT NULL THEN $5::uuid END, 'console')",
                organization.id,
                ids[name],
                organization.project_id,
                sender,
                receiver,
                decided,
                created,
            )

    async def read() -> Any:
        projects = [organization.project_id]
        return (
            [h.id for h in await handoffs.since(organization.id, since, projects)],
            [h.id for h in await handoffs.since(organization.id, since, projects, organization.member_id)],
            await handoffs.since(organization.id, since, []),
        )

    every, mine, none = await in_unit(settings(organization), read, read_only=True)
    assert every == [ids["decided after"], ids["others"], ids["sent after"]]
    assert mine == [ids["decided after"], ids["sent after"]]
    assert none == []


async def connector_session(baton: Any, org: Any) -> uuid.UUID:
    session = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, liveness, "
            "trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'mcp:cowork', 'heartbeat', 'mcp_connector', "
            "now() + interval '10 minutes')",
            org.id,
            session,
            org.member_id,
            org.agent_id,
            org.device_id,
            org.project_id,
        )
    return session


async def waiting_claim(baton: Any, org: Any, session: uuid.UUID, scope: str, minute: int, **parts: Any) -> uuid.UUID:
    claim = uuid.uuid4()
    kind = parts.pop("kind", "named")
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, lease_class, enforcement, "
            "holder_session_id, "
            "holder_member_id, mode, state, named_key, doc_uri, part_scheme, part_value, dataset_namespace, "
            "dataset_name, partition, created_via, queued_at, wait_until) VALUES ($1, $2, $3, $4, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $4, 0), 'connector', $5, $6, $7, "
            "'exclusive', 'waiting', $8, $9, $10, $11, $12, $13, $14::jsonb, 'mcp', $15::timestamptz, "
            "$15::timestamptz + interval '1 hour')",
            org.id,
            claim,
            kind,
            scope,
            "enforced" if kind == "named" else "advisory",
            session,
            org.member_id,
            parts.get("named_key"),
            parts.get("doc_uri"),
            parts.get("part_scheme"),
            parts.get("part_value"),
            parts.get("dataset_namespace"),
            parts.get("dataset_name"),
            parts.get("partition"),
            T0 + dt.timedelta(minutes=minute),
        )
    return claim


async def test_the_waiting_claims_of_several_scopes_read_in_queue_order_with_their_parts(
    baton: Any, context: ApplicationContext, organization: Any
) -> None:
    session = await connector_session(baton, organization)
    report = "doc:sharepoint.example/reports/market.docx"
    dataset = "dataset:postgres://warehouse/sales.orders"
    later_part = await waiting_claim(
        baton,
        organization,
        session,
        report,
        3,
        kind="doc_part",
        doc_uri="sharepoint.example/reports/market.docx",
        part_scheme="heading",
        part_value="market-sizing",
    )
    first_rows = await waiting_claim(
        baton,
        organization,
        session,
        dataset,
        1,
        kind="dataset",
        dataset_namespace="postgres://warehouse",
        dataset_name="sales.orders",
        partition='[["region", "emea"]]',
    )
    queued_topic = await waiting_claim(
        baton, organization, session, "named:topic:pricing", 2, named_key="topic:pricing"
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.claims SET state = 'granted', fencing_token = nextval('baton.fencing_token_seq'), "
            "granted_at = now(), hold_until = now() + interval '8 hours', lease_end = now() + interval '1 hour', "
            "queued_at = NULL, wait_until = NULL WHERE id = $1",
            queued_topic,
        )
    await waiting_claim(baton, organization, session, "named:topic:pricing", 4, named_key="topic:pricing")
    await waiting_claim(baton, organization, session, "named:topic:other", 0, named_key="topic:other")

    async def read() -> Any:
        return await claims.waiting_in_scopes(organization.id, [report, dataset, "named:topic:pricing"])

    found = await in_unit(settings(organization), read, read_only=True)
    assert [claim.id for claim in found][:2] == [first_rows, later_part]
    assert len(found) == 3  # the granted claim of the topic is no waiter, and the other topic was not asked for
    assert found[2].named_key == "topic:pricing"
    rows, part = found[:2]
    assert (rows.dataset_namespace, rows.dataset_name, rows.partition) == (
        "postgres://warehouse",
        "sales.orders",
        (("region", "emea"),),
    )
    assert (part.part_scheme, part.part_value, part.enforcement) == (
        "heading",
        "market-sizing",
        ClaimEnforcement.ADVISORY,
    )
