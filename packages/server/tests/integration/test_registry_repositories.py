"""The registry's repositories against their ports, on the real schema (ADR 0033; data-model.md, "Schema registry and
item types"): published versions are insert-only and withdrawn once, whatever code writes; lists follow listSchemas'
order across pages; item types keep unique keys and prefixes and save by version.

The examples are a research organization's definitions: a research item type, a market-research playbook of one
project, and a finding result kind.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.registry.adapters.persistence import SqlItemTypes, SqlSchemaDocuments
from baton_server.registry.application.ports import (
    ItemTypeRepository,
    ItemTypeTaken,
    SchemaDocumentRepository,
    SchemaQuery,
    VersionTaken,
)
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.item_types import ItemType
from baton_server.registry.domain.refs import Namespace, SchemaKind, SchemaRef
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
documents = SqlSchemaDocuments()
item_types = SqlItemTypes()
texts = TextRepository()


@pytest.fixture
async def registry(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlSchemaDocuments, SqlItemTypes, TextRepository, pool_size=4) as context:
        yield context


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "registry")


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await texts.add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


def built_in(org: Any, ref: str, **document: Any) -> SchemaDocument:
    return SchemaDocument.built_in(
        org_id=org.id, ref=SchemaRef.parse(ref), title=ref.split("/")[1], document=document, now=T0
    )


async def published(org: Any, ref: str, *, project_id: uuid.UUID | None = None, **document: Any) -> SchemaDocument:
    reason = await stored(org, "reason", f"publish {ref}")
    version, _ = SchemaDocument.publish(
        org_id=org.id,
        ref=SchemaRef.parse(ref),
        title=f"Title of {ref}",
        document=document,
        published_by_member_id=org.member_id,
        reason=reason,
        now=T0,
        project_id=project_id,
    )
    return version


async def test_the_beans_implement_the_registry_ports(registry: ApplicationContext) -> None:
    assert isinstance(registry.get_bean(SchemaDocumentRepository), SqlSchemaDocuments)
    assert isinstance(registry.get_bean(ItemTypeRepository), SqlItemTypes)


async def test_a_version_reads_back_as_published_and_is_never_inserted_twice(
    registry: ApplicationContext, organization: Any
) -> None:
    async def publish() -> SchemaDocument:
        version = await published(organization, "org:result-kind/finding-summary@1", fields=["claim", "source"])
        await documents.add(version)
        return version

    version = await in_unit(settings(organization), publish)

    async def read() -> Any:
        return await documents.get(organization.id, version.ref), await documents.many(
            organization.id, [version.ref, SchemaRef.parse("org:result-kind/finding-summary@2")]
        )

    found, many = await in_unit(settings(organization), read, read_only=True)
    assert found is not None
    assert (found.id, found.ref, found.title, dict(found.document), found.digest) == (
        str(version.ref),
        version.ref,
        version.title,
        {"fields": ["claim", "source"]},
        version.digest,
    )
    assert found.reason is not None
    assert found.reason.text == "publish org:result-kind/finding-summary@1"
    assert found.published_by_member_id == organization.member_id
    assert list(many) == [version.ref]

    async def again() -> None:
        await documents.add(version)

    with pytest.raises(VersionTaken):
        await in_unit(settings(organization), again)


async def test_built_in_documents_are_added_once_and_never_updated(
    registry: ApplicationContext, organization: Any
) -> None:
    first = built_in(organization, "baton:item-type/research@1", title="Research", fields=[])

    async def load(document: SchemaDocument) -> Any:
        return await documents.add_missing(organization.id, [document])

    assert await in_unit(settings(organization), lambda: load(first)) == [first.ref]
    changed = built_in(organization, "baton:item-type/research@1", title="Research, changed")
    assert await in_unit(settings(organization), lambda: load(changed)) == []

    async def read() -> Any:
        return await documents.get(organization.id, first.ref)

    stored_version = await in_unit(settings(organization), read, read_only=True)
    assert stored_version is not None
    assert dict(stored_version.document) == {"title": "Research", "fields": []}


async def test_a_version_is_withdrawn_once_and_only_its_withdrawal_may_change(
    baton: Any, registry: ApplicationContext, organization: Any
) -> None:
    async def setup() -> tuple[SchemaDocument, SchemaDocument]:
        wrong = await published(organization, "org:playbook/vendor-due-diligence@1", steps=[])
        fixed = await published(organization, "org:playbook/vendor-due-diligence@2", steps=["screen"])
        await documents.add(wrong)
        await documents.add(fixed)
        return wrong, fixed

    wrong, fixed = await in_unit(settings(organization), setup)

    async def withdraw() -> tuple[bool, bool]:
        reason = await stored(organization, "reason", "the screening step was missing")
        wrong.withdraw(fixed_by=fixed, reason=reason, now=T0 + dt.timedelta(hours=1))
        return await documents.withdraw(wrong), await documents.withdraw(wrong)

    assert await in_unit(settings(organization), withdraw) == (True, False)

    async def read() -> Any:
        return (
            await documents.get(organization.id, wrong.ref),
            await documents.latest(organization.id, wrong.ref.family),
            await documents.latest(organization.id, wrong.ref.family, current=False),
        )

    stored_wrong, current, newest = await in_unit(settings(organization), read, read_only=True)
    assert stored_wrong is not None
    assert stored_wrong.withdrawn_by == fixed.ref
    assert stored_wrong.withdraw_reason is not None
    assert stored_wrong.withdraw_reason.text == "the screening step was missing"
    assert current is not None
    assert newest is not None
    assert current.ref == newest.ref == fixed.ref
    for statement in (
        "UPDATE baton.schema_documents SET title = 'rewritten' WHERE ref = $1",
        "UPDATE baton.schema_documents SET withdrawn_by_ref = NULL, withdrawn_at = NULL WHERE ref = $1",
        "DELETE FROM baton.schema_documents WHERE ref = $1",
    ):
        async with baton.transaction("baton_app", organization.id) as connection:
            with pytest.raises((asyncpg.InsufficientPrivilegeError, asyncpg.ObjectNotInPrerequisiteStateError)):
                await connection.execute(statement, str(wrong.ref))


async def test_latest_skips_a_withdrawn_newest_version(registry: ApplicationContext, organization: Any) -> None:
    async def setup() -> None:
        one = await published(organization, "org:capability/interviewing@1")
        two = await published(organization, "org:capability/interviewing@2")
        three = await published(organization, "org:capability/interviewing@3")
        for version in (one, two, three):
            await documents.add(version)
        reason = await stored(organization, "reason", "wrong scope")
        two.withdraw(fixed_by=three, reason=reason, now=T0)
        await documents.withdraw(two)
        three_reason = await stored(organization, "reason", "wrong again")
        fixed, _ = SchemaDocument.publish(
            org_id=organization.id,
            ref=SchemaRef.parse("org:capability/interviewing@4"),
            title="Interviewing",
            document={},
            published_by_member_id=organization.member_id,
            reason=three_reason,
            now=T0,
        )
        await documents.add(fixed)
        three.withdraw(fixed_by=fixed, reason=three_reason, now=T0)
        await documents.withdraw(three)

    await in_unit(settings(organization), setup)

    async def read() -> Any:
        family = SchemaRef.parse("org:capability/interviewing@1").family
        latest = await documents.latest(organization.id, family)
        assert latest is not None
        return latest.ref.version

    assert await in_unit(settings(organization), read, read_only=True) == 4


async def test_documents_list_in_order_across_pages_and_keep_project_documents_to_their_projects(
    baton: Any, registry: ApplicationContext, organization: Any
) -> None:
    other_project = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id) VALUES ($1, $2, 'lab/market', 'Market', $3)",
            organization.id,
            other_project,
            organization.team_id,
        )

    async def setup() -> None:
        loaded = [
            built_in(organization, "baton:item-type/research@1", item_type="research"),
            built_in(organization, "baton:item-type/research@2", item_type="research"),
            built_in(organization, "baton:playbook/market-research@1", item_type="research"),
        ]
        await documents.add_missing(organization.id, loaded)
        for version in (
            await published(organization, "org:playbook/market-research@1", item_type="research"),
            await published(organization, "org:playbook/market-research@2", item_type="research"),
            await published(organization, "org:playbook/desk-review@1", item_type="document"),
            await published(
                organization, "org:playbook/field-study@1", project_id=organization.project_id, item_type="research"
            ),
            await published(organization, "org:playbook/pricing@1", project_id=other_project, item_type="research"),
        ):
            await documents.add(version)

    await in_unit(settings(organization), setup)
    visible = frozenset({organization.project_id})

    async def every(query: SchemaQuery, limit: int) -> list[str]:
        refs: list[str] = []
        page = PageRequest(limit)
        while True:
            found = await documents.list(organization.id, query, page)
            refs.extend(str(document.ref) for document in found.items)
            if found.next_cursor is None:
                return refs
            page = PageRequest.of(limit, found.next_cursor)

    async def read() -> dict[str, list[str]]:
        return {
            "all": await every(SchemaQuery(visible), 2),
            "playbooks": await every(SchemaQuery(visible, kind=SchemaKind.PLAYBOOK, namespace=Namespace.ORG), 1),
            "latest": await every(SchemaQuery(visible, kind=SchemaKind.PLAYBOOK, latest=True), 10),
            "research": await every(SchemaQuery(visible, kind=SchemaKind.PLAYBOOK, item_type="research"), 3),
            "project": await every(SchemaQuery(visible, project_id=organization.project_id), 10),
        }

    lists = await in_unit(settings(organization), read, read_only=True)
    assert lists["all"] == [
        "baton:item-type/research@2",
        "baton:item-type/research@1",
        "baton:playbook/market-research@1",
        "org:playbook/desk-review@1",
        "org:playbook/field-study@1",
        "org:playbook/market-research@2",
        "org:playbook/market-research@1",
    ]  # the other project's playbook is not visible
    assert lists["playbooks"] == [
        "org:playbook/desk-review@1",
        "org:playbook/field-study@1",
        "org:playbook/market-research@2",
        "org:playbook/market-research@1",
    ]
    assert lists["latest"] == [
        "baton:playbook/market-research@1",
        "org:playbook/desk-review@1",
        "org:playbook/field-study@1",
        "org:playbook/market-research@2",
    ]
    assert lists["research"] == [
        "baton:playbook/market-research@1",
        "org:playbook/field-study@1",
        "org:playbook/market-research@2",
        "org:playbook/market-research@1",
    ]
    assert lists["project"] == ["org:playbook/field-study@1"]

    async def names() -> Any:
        return await documents.names(organization.id, [SchemaKind.PLAYBOOK, SchemaKind.CAPABILITY])

    assert await in_unit(settings(organization), names, read_only=True) == {
        SchemaKind.PLAYBOOK: frozenset({"market-research", "desk-review", "field-study", "pricing"}),
        SchemaKind.CAPABILITY: frozenset(),
    }


def research_type(org: Any, *, key: str = "research", prefix: str = "RS") -> ItemType:
    item_type, _ = ItemType.create(
        org_id=org.id,
        key=key,
        name=key.title(),
        prefix=prefix,
        template_ref=SchemaRef.parse(f"baton:item-type/{key}@1"),
        now=T0,
        built_in=True,
    )
    return item_type


async def templates(org: Any, *keys: str) -> None:
    await documents.add_missing(org.id, [built_in(org, f"baton:item-type/{key}@1") for key in keys])


async def test_item_types_keep_their_keys_and_prefixes_unique(registry: ApplicationContext, organization: Any) -> None:
    async def setup() -> list[str]:
        await templates(organization, "research", "analysis", "survey")
        return list(await item_types.add_missing(organization.id, [research_type(organization)]))

    assert await in_unit(settings(organization), setup) == ["research"]

    async def again() -> list[str]:
        return list(await item_types.add_missing(organization.id, [research_type(organization)]))

    assert await in_unit(settings(organization), again) == []
    for colliding, taken in (
        (research_type(organization), "key"),
        (research_type(organization, key="survey", prefix="RS"), "prefix"),
    ):

        async def add(item_type: ItemType = colliding) -> None:
            await item_types.add(item_type)

        with pytest.raises(ItemTypeTaken, match=taken):
            await in_unit(settings(organization), add)

    async def add_analysis() -> None:
        await item_types.add(research_type(organization, key="analysis", prefix="AN"))

    await in_unit(settings(organization), add_analysis)

    async def read() -> Any:
        return await item_types.list(organization.id, hidden=True), await item_types.get(organization.id, "research")

    listed, research = await in_unit(settings(organization), read, read_only=True)
    assert [(item.key, item.prefix) for item in listed] == [("analysis", "AN"), ("research", "RS")]
    assert research is not None
    assert research.template_ref == SchemaRef.parse("baton:item-type/research@1")


async def test_an_item_type_saves_by_version_and_a_built_in_keeps_its_prefix(
    baton: Any, registry: ApplicationContext, organization: Any
) -> None:
    async def setup() -> None:
        await templates(organization, "research")
        await item_types.add(research_type(organization))

    await in_unit(settings(organization), setup)

    async def hide() -> None:
        item_type = await item_types.get(organization.id, "research")
        assert item_type is not None
        item_type.change(based_on=1, name="Desk research", hidden=True)
        await item_types.save(item_type, based_on=1)

    await in_unit(settings(organization), hide)

    async def stale() -> None:
        item_type = await item_types.get(organization.id, "research")
        assert item_type is not None
        item_type.name = "Field research"
        await item_types.save(item_type, based_on=1)

    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), stale)

    async def read() -> Any:
        return await item_types.list(organization.id, hidden=False), await item_types.get(organization.id, "research")

    shown, research = await in_unit(settings(organization), read, read_only=True)
    assert shown == []
    assert research is not None
    assert (research.name, research.hidden, research.version) == ("Desk research", True, 2)
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="keeps its prefix"):
            await connection.execute("UPDATE baton.item_types SET prefix = 'RE' WHERE key = 'research'")
