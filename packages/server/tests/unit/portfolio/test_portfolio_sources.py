"""Sources of every kind (ADR 0031, R42.1 to R42.5): their addresses, providers and path case, refused credentials
in an address; research corpora as versioned lists of entries that are only ever ended (R42.4); and the URI and
provider id pairs baton learns for a document library, with a contradiction refused (ADR 0031 decision 2)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.application.sources import DocumentIdentity, SourceDeps, SourceService
from baton_server.portfolio.domain.corpus import CorpusEntry
from baton_server.portfolio.domain.sources import (
    PathCase,
    Provider,
    Source,
    SourceKind,
    SourceSettings,
    alias_key,
    source_settings,
)
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.unit.portfolio.fakes import MemoryAliases, MemoryCorpus
from packages.server.tests.unit.portfolio.test_portfolio_services import (
    ANA,
    BEN,
    CARL,
    ORG,
    WEB_TEAM,
    Harness,
    principal,
)

NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
RETRIEVED = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)
LIBRARY = "https://acme.sharepoint.com/sites/research/Shared%20Documents"


def settings(kind: str, url: str, **given: str | None) -> SourceSettings:
    return source_settings(
        SourceKind(kind), url, provider=given.get("provider"), name=given.get("name"), base_uri=given.get("base_uri")
    )


def errors_of(error: ValidationFailed) -> list[tuple[str, str]]:
    return [(entry["pointer"], entry["message"]) for entry in error.extensions["errors"]]


# -- addresses -------------------------------------------------------------------------------------------------------


def test_a_document_library_keeps_its_uri_and_is_case_insensitive_on_sharepoint() -> None:
    found = settings("documents", "HTTPS://Acme.SharePoint.com:443/sites/research/Shared%20Documents#top")
    assert (found.normalized_url, found.provider, found.path_case) == (
        "https://acme.sharepoint.com/sites/research/Shared%20Documents",
        Provider.SHAREPOINT,
        PathCase.INSENSITIVE,
    )


@pytest.mark.parametrize(
    ("kind", "url", "provider", "path_case"),
    [
        ("documents", "https://acme-my.sharepoint.com/personal/ana/Documents", Provider.ONEDRIVE, PathCase.INSENSITIVE),
        ("documents", "https://drive.google.com/drive/folders/1AbC", Provider.GOOGLE_DRIVE, PathCase.SENSITIVE),
        ("documents", "https://acme.atlassian.net/wiki/spaces/RES", Provider.CONFLUENCE, PathCase.SENSITIVE),
        ("documents", "https://www.notion.so/acme/Research-1a2b", Provider.NOTION, PathCase.SENSITIVE),
        ("uri", "https://example.org/reports/2026", Provider.WEB, PathCase.SENSITIVE),
        ("dataset", "s3://research-data/surveys", Provider.S3, PathCase.SENSITIVE),
        ("dataset", "gs://research-data/panels", Provider.GCS, PathCase.SENSITIVE),
        ("dataset", "abfss://lake@acme.dfs.core.windows.net/sales", Provider.AZURE_BLOB, PathCase.SENSITIVE),
        ("dataset", "postgres://db.acme.org:5432/analytics.public.orders", Provider.POSTGRESQL, PathCase.SENSITIVE),
        ("dataset", "bigquery://acme-prod/sales.orders", Provider.BIGQUERY, PathCase.SENSITIVE),
        ("dataset", "snowflake://acme/analytics.public.orders", Provider.SNOWFLAKE, PathCase.SENSITIVE),
        ("uri", "file:///srv/shared/report.pdf", Provider.FILE, PathCase.SENSITIVE),
        ("uri", "urn:isbn:9780131103627", Provider.OTHER, PathCase.SENSITIVE),
        ("git", "git@github.com:Acme/payments.git", Provider.GIT, PathCase.SENSITIVE),
        ("folder", "urn:baton:folder:field-notes", Provider.LOCAL, PathCase.SENSITIVE),
        ("corpus", "urn:baton:corpus:vendor-studies", Provider.OTHER, PathCase.SENSITIVE),
    ],
)
def test_the_provider_and_the_path_case_follow_from_the_address(
    kind: str, url: str, provider: Provider, path_case: PathCase
) -> None:
    found = settings(kind, url)
    assert (found.provider, found.path_case) == (provider, path_case)


def test_a_provider_named_by_the_caller_wins_over_detection() -> None:
    assert settings("uri", "https://intranet.acme.org/x", provider="confluence").provider is Provider.CONFLUENCE


def test_folders_and_corpora_are_named_by_their_urn_and_take_a_display_name() -> None:
    folder = settings("folder", "URN:baton:folder:Field-Notes", name="Field notes")
    corpus = settings("corpus", "urn:baton:corpus:vendor-studies", name="Vendor studies")
    assert (folder.normalized_url, folder.display_url) == ("urn:baton:folder:field-notes", "Field notes")
    assert (corpus.normalized_url, corpus.corpus_version) == ("urn:baton:corpus:vendor-studies", 1)
    assert settings("documents", LIBRARY).corpus_version is None


@pytest.mark.parametrize(
    ("kind", "url"),
    [("corpus", "urn:baton:folder:notes"), ("folder", "https://example.org/x"), ("corpus", "urn:baton:corpus:")],
)
def test_a_folder_or_corpus_address_is_its_own_urn(kind: str, url: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        settings(kind, url)
    assert errors_of(raised.value)[0][0] == "/url"


def test_a_dataset_is_a_namespace_and_a_name() -> None:
    found = settings("dataset", "Postgres://DB.acme.org:5432/analytics.public.Orders")
    assert found.normalized_url == "postgres://db.acme.org:5432/analytics.public.Orders"
    with pytest.raises(ValidationFailed):
        settings("dataset", "postgres://db.acme.org:5432")


def test_a_folder_syncing_a_sharepoint_library_is_case_insensitive_and_only_folders_sync() -> None:
    folder = settings("folder", "urn:baton:folder:research", base_uri=LIBRARY)
    assert (folder.base_uri, folder.path_case) == (
        "https://acme.sharepoint.com/sites/research/Shared%20Documents",
        PathCase.INSENSITIVE,
    )
    with pytest.raises(ValidationFailed) as raised:
        settings("documents", LIBRARY, base_uri=LIBRARY)
    assert errors_of(raised.value) == [("/base_uri", "only a folder syncs a library")]
    with pytest.raises(ValidationFailed) as raised:
        settings("documents", LIBRARY, name="Research")
    assert errors_of(raised.value) == [("/name", "only folder and corpus sources have a name")]


@pytest.mark.parametrize(
    ("kind", "url", "part"),
    [
        ("documents", "https://ana:secret@acme.sharepoint.com/sites/x", "password"),
        ("uri", "https://ana@example.org/report", "user"),
        ("uri", "https://example.org/report?sig=abc123", "query parameter sig"),
        ("documents", "https://example.org/docs?access_token=abc", "query parameter access_token"),
        ("git", "https://ana:ghp_token@github.com/acme/payments.git", "password"),
        ("dataset", "snowflake://ana:pw@acme/db.orders", "password"),
    ],
)
def test_an_address_with_credentials_is_refused_naming_the_part(kind: str, url: str, part: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        settings(kind, url)
    assert raised.value.slug is ProblemType.CREDENTIALS_IN_ADDRESS
    assert errors_of(raised.value) == [("/url", part)]


def test_a_git_remote_over_ssh_keeps_its_user() -> None:
    assert settings("git", "ssh://git@github.com/acme/payments.git").normalized_url == "github.com/acme/payments"


# -- document aliases ------------------------------------------------------------------------------------------------


def library(path_case: PathCase = PathCase.INSENSITIVE) -> Source:
    return Source(
        uuid.uuid4(),
        ORG,
        SourceKind.DOCUMENTS,
        "https://acme.sharepoint.com/sites/research/Shared%20Documents",
        LIBRARY,
        NOW,
        provider=Provider.SHAREPOINT,
        path_case=path_case,
    )


def test_an_alias_key_folds_the_path_of_a_case_insensitive_library() -> None:
    uri = "https://ACME.sharepoint.com/sites/Research/Shared%20Documents/Q4/Report.docx"
    assert alias_key(library(), uri) == "https://acme.sharepoint.com/sites/research/shared%20documents/q4/report.docx"
    exact = "https://acme.sharepoint.com/sites/research/Shared%20Documents/Q4/Report.docx"
    assert alias_key(library(PathCase.SENSITIVE), exact) == exact
    with pytest.raises(ValidationFailed):
        alias_key(library(PathCase.SENSITIVE), uri)


def test_an_alias_names_a_document_of_its_own_library() -> None:
    with pytest.raises(ValidationFailed) as raised:
        alias_key(library(), "https://acme.sharepoint.com/sites/other/report.docx")
    assert errors_of(raised.value) == [("/uri", "not a document of this source")]


# -- corpus entries --------------------------------------------------------------------------------------------------

BY = Attribution(org_id=ORG, trust=TrustLevel.CONSOLE, member_id=ANA)


def entry(**changes: object) -> CorpusEntry:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "org_id": ORG,
        "source_id": uuid.uuid4(),
        "version": 2,
        "uri": "https://example.org/vendor-a.pdf",
        "result_id": None,
        "title": "Vendor A annual review",
        "retrieved_at": RETRIEVED,
        "by": BY,
        "now": NOW,
    }
    values.update(changes)
    found, _ = CorpusEntry.add(**values)  # type: ignore[arg-type]
    return found


def test_an_entry_is_a_uri_or_a_document_version_never_both() -> None:
    for uri, result in ((None, None), ("https://example.org/a", uuid.uuid4())):
        with pytest.raises(ValidationFailed) as raised:
            entry(uri=uri, result_id=result)
        assert errors_of(raised.value) == [("/uri", "exactly one of uri and result")]


def test_an_added_entry_journals_its_version_and_reference() -> None:
    added, events = CorpusEntry.add(
        id=uuid.uuid4(),
        org_id=ORG,
        source_id=uuid.uuid4(),
        version=3,
        uri=None,
        result_id=uuid.UUID(int=7),
        title="Survey 2026",
        retrieved_at=RETRIEVED,
        by=BY,
        now=NOW,
    )
    assert [(event.type, event.subject_type, dict(event.payload)) for event in events] == [
        (
            "corpus.entry_added",
            "source",
            {"entry": str(added.id), "corpus_version": 3, "uri": None, "result": str(uuid.UUID(int=7))},
        )
    ]


def test_an_entry_is_ended_once_and_stays_in_the_versions_before() -> None:
    found = entry(version=2)
    events = found.remove(version=5)
    assert found.removed_in_version == 5
    assert dict(events[0].payload)["corpus_version"] == 5
    with pytest.raises(TransitionNotAllowed):
        found.remove(version=6)


# -- the services ----------------------------------------------------------------------------------------------------


class Sources:
    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.corpus = MemoryCorpus(harness.sources)
        self.aliases = MemoryAliases()
        deps = harness.service.deps
        self.service = SourceService(
            SourceDeps(
                sources=deps.sources,
                bindings=deps.bindings,
                corpus=self.corpus,
                aliases=self.aliases,
                access=harness.service.access,
                journal=deps.journal,
                clock=deps.clock,
            )
        )

    async def corpus_source(self, project_id: uuid.UUID) -> uuid.UUID:
        bound = await self.harness.service.bind_source(
            principal(ANA), project_id, url="urn:baton:corpus:vendor-studies", kind="corpus", name="Vendor studies"
        )
        return bound.source.id

    async def library_source(self, project_id: uuid.UUID, by: uuid.UUID = ANA) -> uuid.UUID:
        bound = await self.harness.service.bind_source(principal(by), project_id, url=LIBRARY, kind="documents")
        return bound.source.id

    async def add(self, source_id: uuid.UUID, title: str, who: uuid.UUID = BEN) -> CorpusEntry:
        return await self.service.add_entry(
            principal(who), source_id, uri=f"https://example.org/{title}.pdf", result_id=None, title=title,
            retrieved_at=RETRIEVED,
        )  # fmt: skip


@pytest.fixture
def harness() -> Harness:
    return Harness()


async def test_binding_every_kind_records_its_settings(harness: Harness) -> None:
    project_id = await harness.register()
    folder = await harness.service.bind_source(
        principal(ANA), project_id, url="urn:baton:folder:research", kind="folder", name="Research", base_uri=LIBRARY
    )
    dataset = await harness.service.bind_source(
        principal(ANA), project_id, url="s3://research-data/surveys", kind="dataset"
    )
    assert (folder.source.display_url, folder.source.path_case, folder.source.base_uri) == (
        "Research",
        PathCase.INSENSITIVE,
        "https://acme.sharepoint.com/sites/research/Shared%20Documents",
    )
    assert (dataset.source.provider, dataset.source.kind) == (Provider.S3, SourceKind.DATASET)
    assert [entry.payload["normalized_url"] for entry in harness.entries("source.bound")] == [
        "urn:baton:folder:research",
        "s3://research-data/surveys",
    ]


async def test_a_dataset_claim_finds_its_projects_bound_dataset_source_by_namespace_and_name(harness: Harness) -> None:
    """A dataset claim names its dataset as OpenLineage does (a namespace and a name, D271): the project's bound
    dataset source at that address is its source, or the bound object storage prefix it lies under; a dataset of
    another project's source, or an address that is no dataset, has none."""
    payments = await harness.register()
    research = await harness.register("acme/research")
    orders = await harness.service.bind_source(
        principal(ANA), payments, url="postgres://db.acme.example:5432/sales.public.orders", kind="dataset"
    )
    surveys = await harness.service.bind_source(
        principal(ANA), payments, url="s3://research-data/surveys/", kind="dataset"
    )
    await harness.service.bind_source(principal(ANA), research, url="warehouse://dw/sales/orders", kind="dataset")
    find = harness.service.dataset_source

    assert await find(ORG, payments, "postgres://DB.acme.example:5432", "sales.public.orders") == orders.source.id
    assert await find(ORG, payments, "s3://research-data", "surveys/2026/wave-1.parquet") == surveys.source.id
    assert await find(ORG, payments, "s3://research-data", "surveys-old/wave-1.parquet") is None
    assert await find(ORG, payments, "warehouse://dw", "sales/orders") is None
    assert await find(ORG, payments, "sales", "orders") is None


async def test_a_dataset_whose_name_extends_a_bound_tables_name_is_not_under_that_table(harness: Harness) -> None:
    """Only an object storage prefix (an address ending in ``/``) holds the datasets under it: a table's address is a
    prefix of another table's name without holding it."""
    payments = await harness.register()
    await harness.service.bind_source(
        principal(ANA), payments, url="postgres://db.acme.example:5432/sales.public.orders", kind="dataset"
    )
    find = harness.service.dataset_source

    assert await find(ORG, payments, "postgres://db.acme.example:5432", "sales.public.orders_2025") is None


async def test_a_corpus_moves_to_a_new_version_on_each_add_and_remove(harness: Harness) -> None:
    """AC-244 (in part: the dataset source): A dataset is an address only, and a corpus is versioned."""
    sources = Sources(harness)
    project_id = await harness.register()
    corpus = await sources.corpus_source(project_id)
    first = await sources.add(corpus, "vendor-a")
    second = await sources.add(corpus, "vendor-b")
    await sources.service.remove_entry(principal(BEN), corpus, first.id)
    assert (first.added_in_version, second.added_in_version) == (2, 3)
    current = await sources.service.entries(principal(CARL), corpus, version=None, page=PageRequest.of(None, None))
    assert (current.version, [e.title for e in current.page.items]) == (4, ["vendor-b"])
    before = await sources.service.entries(principal(CARL), corpus, version=3, page=PageRequest.of(None, None))
    assert [e.title for e in before.page.items] == ["vendor-a", "vendor-b"]
    assert [(e.payload["corpus_version"], e.type) for e in harness.entries("corpus.entry_added")] == [
        (2, "corpus.entry_added"),
        (3, "corpus.entry_added"),
    ]
    [removed] = harness.entries("corpus.entry_removed")
    assert (removed.payload["entry"], removed.payload["corpus_version"]) == (str(first.id), 4)


async def test_a_version_after_the_current_one_is_not_there_yet(harness: Harness) -> None:
    sources = Sources(harness)
    corpus = await sources.corpus_source(await harness.register())
    with pytest.raises(ValidationFailed) as raised:
        await sources.service.entries(principal(BEN), corpus, version=2, page=PageRequest.of(None, None))
    assert errors_of(raised.value) == [("/corpus_version", "the corpus is at version 1")]


async def test_only_contributors_of_the_corpus_project_add_and_others_do_not_see_it(harness: Harness) -> None:
    sources = Sources(harness)
    corpus = await sources.corpus_source(await harness.register(visibility="team"))
    with pytest.raises(NotFound):
        await sources.add(corpus, "vendor-c", who=CARL)
    viewer_project = await harness.register("acme/web", team=WEB_TEAM, by=CARL)
    shared = await sources.library_source(viewer_project, by=CARL)
    with pytest.raises(Forbidden):
        await sources.service.report_alias(
            principal(BEN), shared, uri=f"{LIBRARY}/a.docx", provider_id="sharepoint:b!x!01A"
        )


async def test_a_viewer_of_the_corpus_project_reads_entries_but_adds_none(harness: Harness) -> None:
    sources = Sources(harness)
    corpus = await sources.corpus_source(await harness.register())
    with pytest.raises(Forbidden):
        await sources.add(corpus, "vendor-c", who=CARL)
    listed = await sources.service.entries(principal(CARL), corpus, version=None, page=PageRequest.of(None, None))
    assert (listed.version, list(listed.page.items)) == (1, [])


async def test_corpus_entries_belong_to_a_corpus(harness: Harness) -> None:
    sources = Sources(harness)
    library_id = await sources.library_source(await harness.register())
    with pytest.raises(NotFound):
        await sources.add(library_id, "vendor-a")


async def test_a_corpus_entry_address_that_carries_a_secret_is_refused(harness: Harness) -> None:
    sources = Sources(harness)
    corpus_id = await sources.corpus_source(await harness.register())
    with pytest.raises(ValidationFailed) as raised:
        await sources.service.add_entry(
            principal(BEN), corpus_id, uri="https://example.org/report.pdf?token=abc123", result_id=None,
            title="Report", retrieved_at=RETRIEVED,
        )  # fmt: skip
    assert raised.value.slug is ProblemType.CREDENTIALS_IN_ADDRESS


async def test_a_removed_entry_cannot_be_removed_again(harness: Harness) -> None:
    sources = Sources(harness)
    corpus = await sources.corpus_source(await harness.register())
    added = await sources.add(corpus, "vendor-a")
    await sources.service.remove_entry(principal(BEN), corpus, added.id)
    with pytest.raises(TransitionNotAllowed):
        await sources.service.remove_entry(principal(BEN), corpus, added.id)


async def test_a_reported_alias_is_learned_once_and_a_contradiction_is_refused(harness: Harness) -> None:
    sources = Sources(harness)
    library_id = await sources.library_source(await harness.register())
    uri = f"{LIBRARY}/Q4/Report.docx"
    learned = await sources.service.report_alias(principal(BEN), library_id, uri=uri, provider_id="sharepoint:b!x!01A")
    again = await sources.service.report_alias(
        principal(BEN), library_id, uri=uri.upper().replace("HTTPS", "https"), provider_id="sharepoint:b!x!01A"
    )
    assert again.id == learned.id
    assert [dict(e.payload) for e in harness.entries("document.alias_learned")] == [
        {"uri_key": learned.uri_key, "provider_id": "sharepoint:b!x!01A"}
    ]
    with pytest.raises(Conflict) as raised:
        await sources.service.report_alias(principal(BEN), library_id, uri=uri, provider_id="sharepoint:b!x!02B")
    assert raised.value.slug is ProblemType.ALIAS_CONFLICT
    moved = await sources.service.report_alias(
        principal(BEN), library_id, uri=f"{LIBRARY}/Archive/Report.docx", provider_id="sharepoint:b!x!01A"
    )
    listed = await sources.service.aliases_of(principal(CARL), library_id, PageRequest.of(None, None))
    assert [alias.id for alias in listed.items] == [learned.id, moved.id]


async def test_a_documents_identity_is_its_library_its_key_and_its_learned_provider_id(harness: Harness) -> None:
    sources = Sources(harness)
    project_id = await harness.register()
    library_id = await sources.library_source(project_id)
    uri = f"{LIBRARY}/Q4/Report.docx"
    await sources.service.report_alias(principal(BEN), library_id, uri=uri, provider_id="sharepoint:b!x!01A")
    by_uri = await sources.service.document_identity(ORG, project_id, uri=uri.replace("Report", "REPORT"))
    assert by_uri == DocumentIdentity(
        library_id,
        "insensitive",
        "https://acme.sharepoint.com/sites/research/shared%20documents/q4/report.docx",
        "sharepoint:b!x!01A",
    )
    by_provider = await sources.service.document_identity(ORG, project_id, provider_id="sharepoint:b!x!01A")
    assert by_provider == by_uri
    unpaired = await sources.service.document_identity(ORG, project_id, uri=f"{LIBRARY}/Q4/Plan.docx")
    assert unpaired is not None
    assert (unpaired.source_id, unpaired.provider_id) == (library_id, None)


async def test_a_document_outside_every_library_of_the_project_has_no_identity(harness: Harness) -> None:
    sources = Sources(harness)
    project_id = await harness.register()
    await sources.library_source(project_id)
    assert (
        await sources.service.document_identity(ORG, project_id, uri="https://acme.sharepoint.com/sites/x/a.docx")
        is None
    )
    assert await sources.service.document_identity(ORG, project_id, provider_id="sharepoint:b!x!99Z") is None
    with pytest.raises(ValidationFailed):
        await sources.service.document_identity(ORG, project_id)


async def test_a_folder_syncing_a_library_names_the_library_for_its_paths(harness: Harness) -> None:
    project_id = await harness.register()
    folder = await harness.service.bind_source(
        principal(ANA), project_id, url="urn:baton:folder:research", kind="folder", name="Research", base_uri=LIBRARY
    )
    found = await PortfolioApi(harness.service).project_of_path(ORG, folder.source.id, "Q4/report.docx")
    assert found is not None
    assert (found.project_id, found.source_kind, found.base_uri) == (project_id, "folder", folder.source.base_uri)
    assert found.base_uri is not None
