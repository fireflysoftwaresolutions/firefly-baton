"""Sources of every kind and their bindings to projects (R2.2, R2.3, R2.5, R42.1 to R42.5, OQ-16, ADR 0031).

A source is a document library or a single document by URI (``documents``), a folder that is not git
(``folder``, named ``urn:baton:folder:<name>``, optionally syncing a library), a dataset (``<namespace>/<name>`` as
OpenLineage names it), a research corpus (``urn:baton:corpus:<name>``, a versioned list of entries), any other URI
(``uri``), or a git repository by its normalized remote. Each records its provider, detected from the address
unless the caller names it, and its path case: insensitive for SharePoint and OneDrive libraries and the folders
that sync them, sensitive otherwise. An address with a user, a password or a token-like query parameter is refused
with ``credentials-in-address`` naming the part (R42.5); a git remote over SSH keeps its user, which is no secret.

A binding ties a source, or a path prefix of it, to one project; the prefixes of one source are pairwise disjoint,
which the database's exclusion constraint enforces (the persistence adapter answers a violation with
``BindingOverlap``).
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from pyfly.domain import AggregateRoot

from baton_protocol.paths import (
    InvalidPathError,
    InvalidResourceError,
    normalize_document_uri,
    normalize_remote,
    path_key,
    validate_wire_path,
)
from baton_protocol.paths.text import has_control, nfc
from baton_protocol.problems import ProblemType
from baton_server.portfolio.domain.values import parse_enum
from baton_server.shared.kernel.errors import Conflict, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent


class SourceKind(StrEnum):
    GIT = "git"
    DOCUMENTS = "documents"
    FOLDER = "folder"
    DATASET = "dataset"
    CORPUS = "corpus"
    URI = "uri"


class Provider(StrEnum):
    GIT = "git"
    SHAREPOINT = "sharepoint"
    ONEDRIVE = "onedrive"
    GOOGLE_DRIVE = "google_drive"
    CONFLUENCE = "confluence"
    NOTION = "notion"
    WEB = "web"
    LOCAL = "local"
    S3 = "s3"
    GCS = "gcs"
    AZURE_BLOB = "azure_blob"
    POSTGRESQL = "postgresql"
    BIGQUERY = "bigquery"
    SNOWFLAKE = "snowflake"
    FILE = "file"
    OTHER = "other"


class PathCase(StrEnum):
    SENSITIVE = "sensitive"
    INSENSITIVE = "insensitive"


NAMED_KINDS: Final = frozenset({SourceKind.FOLDER, SourceKind.CORPUS})
_URN: Final = re.compile(r"^urn:baton:(?P<kind>folder|corpus):(?P<name>[a-z0-9][a-z0-9._~-]{0,199})$")
_DATASET: Final = re.compile(r"^(?P<scheme>[a-z][a-z0-9+.-]*)://(?P<authority>[^/\s]+)/(?P<name>\S+)$")
# Query parameters that carry a secret: tokens, signatures, keys and passwords (R42.5).
_SECRET_PARAMETERS: Final = frozenset(
    {
        "token",
        "access_token",
        "id_token",
        "refresh_token",
        "auth",
        "authorization",
        "sig",
        "signature",
        "key",
        "api_key",
        "apikey",
        "secret",
        "client_secret",
        "password",
        "pwd",
        "code",
        "x-amz-signature",
        "x-amz-security-token",
        "x-amz-credential",
        "x-goog-signature",
        "x-goog-credential",
        "se",
        "sp",
        "sv",
    }
)
_INSENSITIVE_PROVIDERS: Final = frozenset({Provider.SHAREPOINT, Provider.ONEDRIVE})
# Azure storage names its container where a URL has its user: abfss://<container>@<account>.dfs.core.windows.net.
_CONTAINERS: Final = frozenset({"abfs", "abfss", "wasb", "wasbs"})
_SCHEME_PROVIDERS: Final = {
    "s3": Provider.S3,
    "s3a": Provider.S3,
    "gs": Provider.GCS,
    "abfs": Provider.AZURE_BLOB,
    "abfss": Provider.AZURE_BLOB,
    "wasb": Provider.AZURE_BLOB,
    "wasbs": Provider.AZURE_BLOB,
    "postgres": Provider.POSTGRESQL,
    "postgresql": Provider.POSTGRESQL,
    "bigquery": Provider.BIGQUERY,
    "snowflake": Provider.SNOWFLAKE,
    "file": Provider.FILE,
}
_HOST_PROVIDERS: Final = (
    ("-my.sharepoint.com", Provider.ONEDRIVE),
    ("sharepoint.com", Provider.SHAREPOINT),
    ("onedrive.live.com", Provider.ONEDRIVE),
    ("1drv.ms", Provider.ONEDRIVE),
    ("drive.google.com", Provider.GOOGLE_DRIVE),
    ("docs.google.com", Provider.GOOGLE_DRIVE),
    ("atlassian.net", Provider.CONFLUENCE),
    ("notion.so", Provider.NOTION),
    ("notion.site", Provider.NOTION),
    ("blob.core.windows.net", Provider.AZURE_BLOB),
    ("dfs.core.windows.net", Provider.AZURE_BLOB),
)
_PERCENT: Final = re.compile(r"%[0-9a-f]{2}")
_SCHEME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


@dataclass(frozen=True, slots=True)
class SourceSettings:
    """What an address makes of a new source: its key, how it shows, its provider and path case."""

    normalized_url: str
    display_url: str
    provider: Provider
    path_case: PathCase
    base_uri: str | None = None
    corpus_version: int | None = None


def refuse_credentials(kind: SourceKind, url: str, pointer: str = "/url") -> None:
    """422 ``credentials-in-address`` for a password, a user (except a git remote's or an Azure container's) or a
    secret query parameter, naming the part (R42.5)."""
    text = url.strip()
    parts = urlsplit(text) if "://" in text else None
    part: str | None = None
    if parts is not None:
        if parts.password is not None:
            part = "password"
        elif parts.username is not None and kind is not SourceKind.GIT and parts.scheme.lower() not in _CONTAINERS:
            part = "user"
        else:
            for name, _ in parse_qsl(parts.query, keep_blank_values=True):
                if name.lower() in _SECRET_PARAMETERS:
                    part = f"query parameter {name}"
                    break
    if part is not None:
        raise ValidationFailed(
            "The address carries a credential; bind the source without it.",
            errors=[(pointer, part)],
            slug=ProblemType.CREDENTIALS_IN_ADDRESS,
        )


def detect_provider(kind: SourceKind, normalized_url: str) -> Provider:
    """The provider an address names: git for a repository, local for a folder, by scheme, then by host."""
    if kind is SourceKind.GIT:
        return Provider.GIT
    if kind is SourceKind.FOLDER:
        return Provider.LOCAL
    if kind is SourceKind.CORPUS:
        return Provider.OTHER
    parts = urlsplit(normalized_url)
    by_scheme = _SCHEME_PROVIDERS.get(parts.scheme)
    if by_scheme is not None:
        return by_scheme
    host = (parts.hostname or "").lower()
    for suffix, provider in _HOST_PROVIDERS:
        if host.endswith(suffix) if suffix.startswith("-") else host == suffix or host.endswith("." + suffix):
            return provider
    return Provider.WEB if parts.scheme in ("http", "https") else Provider.OTHER


def _urn(kind: SourceKind, url: str) -> str:
    match = _URN.match(url.strip().lower())
    if match is None or match["kind"] != kind.value:
        raise ValidationFailed(
            f"A {kind.value} source is named urn:baton:{kind.value}:<name>, with 1 to 200 letters, digits, '.', '_', "
            "'~' or '-'.",
            errors=[("/url", f"not a urn:baton:{kind.value} name")],
        )
    return match.group(0)


def _dataset(url: str) -> str:
    text = url.strip()
    match = _DATASET.match(text[: text.index("://")].lower() + text[text.index("://") :]) if "://" in text else None
    if match is None or len(text) > 2048 or has_control(text):
        raise ValidationFailed(
            "A dataset is its namespace and name: <scheme>://<authority>/<name>.",
            errors=[("/url", "not a dataset namespace and name")],
        )
    return f"{match['scheme']}://{match['authority'].lower()}/{match['name']}"


def dataset_address(namespace: str, name: str) -> str | None:
    """A dataset's address as a dataset source stores it (``<scheme>://<authority>/<name>``, from an OpenLineage
    namespace and name); None when the two name no such address."""
    try:
        return _dataset(f"{namespace}/{name}")
    except ValidationFailed:
        return None


def _any_uri(url: str) -> str:
    """Any other URI: with a host, normalized as a document URI; without one (``file:///…``, ``urn:…``, ``doi:…``),
    its scheme in lower case and the rest as written."""
    text = nfc(url.strip())
    match = _SCHEME.match(text)
    if match is None or len(text) > 2048 or has_control(text) or " " in text or len(text) <= len(match.group(0)):
        raise ValidationFailed("Not a URI.", errors=[("/url", "not a URI")])
    if urlsplit(text).hostname:
        return normalize_source_url(SourceKind.URI, text)
    return match.group(0).lower() + text[len(match.group(0)) :]


def source_settings(
    kind: SourceKind, url: str, *, provider: str | None = None, name: str | None = None, base_uri: str | None = None
) -> SourceSettings:
    """A new source's settings from what ``bindSource`` names (ADR 0031 decision 1)."""
    refuse_credentials(kind, url)
    if base_uri is not None and kind is not SourceKind.FOLDER:
        raise ValidationFailed(
            "Only a folder syncs a library.", errors=[("/base_uri", "only a folder syncs a library")]
        )
    if name is not None and kind not in NAMED_KINDS:
        raise ValidationFailed(
            "Only folder and corpus sources have a name.",
            errors=[("/name", "only folder and corpus sources have a name")],
        )
    if kind in NAMED_KINDS:
        normalized = _urn(kind, url)
    elif kind is SourceKind.DATASET:
        normalized = _dataset(url)
    elif kind is SourceKind.URI:
        normalized = _any_uri(url)
    else:
        normalized = normalize_source_url(kind, url)
    chosen = parse_enum(Provider, provider, "/provider") if provider is not None else detect_provider(kind, normalized)
    synced: str | None = None
    insensitive = chosen in _INSENSITIVE_PROVIDERS
    if base_uri is not None:
        refuse_credentials(SourceKind.DOCUMENTS, base_uri, "/base_uri")
        synced = normalize_source_url(SourceKind.DOCUMENTS, base_uri, pointer="/base_uri")
        insensitive = insensitive or detect_provider(SourceKind.DOCUMENTS, synced) in _INSENSITIVE_PROVIDERS
    shown = name.strip() if name is not None and name.strip() else url.strip()
    return SourceSettings(
        normalized_url=normalized,
        display_url=shown,
        provider=chosen,
        path_case=PathCase.INSENSITIVE if insensitive else PathCase.SENSITIVE,
        base_uri=synced,
        corpus_version=1 if kind is SourceKind.CORPUS else None,
    )


def _folded(uri: str) -> str:
    """A normalized URI with its path casefolded and its percent-escapes kept in upper case."""
    parts = urlsplit(uri)
    path = _PERCENT.sub(lambda match: match.group(0).upper(), parts.path.casefold())
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def alias_key(source: Source, uri: str) -> str:
    """The key a document's URI has in its library: normalized, its path casefolded when the library's path case is
    insensitive; 422 when the URI is not inside the library."""
    key = normalize_source_url(SourceKind.DOCUMENTS, uri, pointer="/uri")
    base = source.normalized_url
    if source.path_case is PathCase.INSENSITIVE:
        key, base = _folded(key), _folded(base)
    if key != base and not key.startswith(base.rstrip("/") + "/"):
        raise ValidationFailed(
            "The URI is not a document of this source.", errors=[("/uri", "not a document of this source")]
        )
    return key


class BindingOverlap(Conflict):
    """A binding whose prefix overlaps a live binding of the same source (R2.3)."""

    def __init__(self) -> None:
        super().__init__(
            ProblemType.BINDING_OVERLAP,
            "The source already has a binding whose path prefix overlaps this one; "
            "prefixes of one source are disjoint.",
        )


def normalize_source_url(kind: SourceKind | str, url: str, *, pointer: str = "/url") -> str:
    """The key that identifies a git or URI source in the organization (one source per normalized URL)."""
    try:
        if SourceKind(kind) is SourceKind.GIT:
            return normalize_remote(url)
        return normalize_document_uri(url)
    except (InvalidResourceError, ValueError) as error:
        raise ValidationFailed(
            "The URL is not a remote repository or a document URI.", errors=[(pointer, str(error))]
        ) from error


def normalize_path_prefix(prefix: str, *, case_sensitive: bool = False) -> str:
    """A prefix in its key form: no leading or trailing ``/``, segments casefolded; ``''`` binds the whole source."""
    trimmed = prefix.strip("/")
    if trimmed == "":
        return ""
    try:
        validate_wire_path(trimmed)
    except InvalidPathError as error:
        raise ValidationFailed(
            "The path prefix is not a repository path.", errors=[("/path_prefix", str(error))]
        ) from error
    return "/".join(path_key(trimmed, case_sensitive=case_sensitive))


def _segments(prefix: str) -> tuple[str, ...]:
    return tuple(prefix.split("/")) if prefix else ()


def prefix_covers(prefix: str, key: tuple[str, ...]) -> bool:
    segments = _segments(prefix)
    return key[: len(segments)] == segments


def prefixes_overlap(a: str, b: str) -> bool:
    """Two prefixes overlap when one is a whole-segment prefix of the other (``''`` overlaps everything)."""
    left, right = _segments(a), _segments(b)
    shorter = min(len(left), len(right))
    return left[:shorter] == right[:shorter]


@dataclass(frozen=True, slots=True)
class Source:
    id: uuid.UUID
    org_id: uuid.UUID
    kind: SourceKind
    normalized_url: str
    display_url: str
    created_at: dt.datetime
    provider: Provider = Provider.OTHER
    path_case: PathCase = PathCase.SENSITIVE
    base_uri: str | None = None
    corpus_version: int | None = None
    """corpus: its current version; each added or removed entry moves it to the next (R42.4)."""
    base_source_id: uuid.UUID | None = None
    """folder: the documents source of the library it syncs, when that library is a source too."""

    @classmethod
    def of(
        cls,
        id: uuid.UUID,
        org_id: uuid.UUID,
        kind: SourceKind,
        settings: SourceSettings,
        now: dt.datetime,
        *,
        base_source_id: uuid.UUID | None = None,
    ) -> Source:
        return cls(
            id,
            org_id,
            kind,
            settings.normalized_url,
            settings.display_url,
            now,
            provider=settings.provider,
            path_case=settings.path_case,
            base_uri=settings.base_uri,
            corpus_version=settings.corpus_version,
            base_source_id=base_source_id,
        )


@dataclass(slots=True, eq=False)
class Binding(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    project_id: uuid.UUID
    source_id: uuid.UUID
    path_prefix: str
    created_at: dt.datetime
    normalized_url: str = ""
    unbound_at: dt.datetime | None = None

    @classmethod
    def bind(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        normalized_url: str,
        path_prefix: str,
        now: dt.datetime,
    ) -> tuple[Binding, list[DomainEvent]]:
        binding = cls(id, org_id, project_id, source_id, path_prefix, now, normalized_url)
        return binding, [binding._event("source.bound")]

    @property
    def live(self) -> bool:
        return self.unbound_at is None

    def unbind(self, now: dt.datetime) -> list[DomainEvent]:
        if not self.live:
            raise TransitionNotAllowed("binding", "unbound", "unbind", [])
        self.unbound_at = now
        return [self._event("source.unbound")]

    def _event(self, event_type: str) -> DomainEvent:
        payload = {
            "source": str(self.source_id),
            "normalized_url": self.normalized_url,
            "path_prefix": self.path_prefix,
        }
        return DomainEvent(event_type, "binding", self.id, payload)


def overlapping(bindings: Iterable[Binding], source_id: uuid.UUID, prefix: str) -> Binding | None:
    """The live binding of the source that overlaps ``prefix``, if any (the check before the constraint)."""
    for binding in bindings:
        if binding.live and binding.source_id == source_id and prefixes_overlap(binding.path_prefix, prefix):
            return binding
    return None


def binding_for_path(bindings: Iterable[Binding], path: str | None, *, case_sensitive: bool = False) -> Binding | None:
    """The live binding that covers ``path``; with no path, the source's whole-source binding only."""
    live = [binding for binding in bindings if binding.live]
    if path is None:
        return next((binding for binding in live if binding.path_prefix == ""), None)
    trimmed = path.strip("/")
    try:
        key = path_key(validate_wire_path(trimmed), case_sensitive=case_sensitive) if trimmed else ()
    except InvalidPathError:
        return None
    covering = [binding for binding in live if prefix_covers(binding.path_prefix, key)]
    return max(covering, key=lambda binding: len(_segments(binding.path_prefix)), default=None)
