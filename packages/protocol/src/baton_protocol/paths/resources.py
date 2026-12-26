"""Resource keys: the text form of a claimed resource (claims.md, "Resource kinds and the key grammar").

```
resource-key = item-key / activity-key / path-key / doc-key / named-key
path-key     = "path:" source-id "@" branch-scope ":" pattern
```

The branch scope is a pattern, which never holds ``:`` in practice for git branches; the first ``:`` after the
``@`` ends it, and the rest is the path pattern (which may hold ``:``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from baton_protocol.ids import is_human_id, prefix_of
from baton_protocol.paths.documents import normalize_document_uri
from baton_protocol.paths.errors import InvalidPatternError, InvalidResourceError
from baton_protocol.paths.patterns import parse_pattern

ResourceKind = Literal["path", "doc", "named", "item", "activity"]

_NAMED_KIND = re.compile(r"^[a-z0-9-]{1,40}$")
MAX_NAMED_LENGTH = 200
MAX_NAME_LENGTH = 159


@dataclass(frozen=True, slots=True)
class ResourceKey:
    """A parsed resource key. ``value`` is the pattern, URI, ``kind:name``, item id or activity id."""

    kind: ResourceKind
    value: str
    source: str | None = None
    branch_scope: str | None = None


def validate_named_resource(kind: str, name: str) -> str:
    """``kind:name`` of a named resource, compared exactly; raises ``InvalidResourceError``."""
    if not _NAMED_KIND.match(kind):
        raise InvalidResourceError("named-kind", "a named resource kind is 1 to 40 lowercase letters, digits or '-'")
    if not 1 <= len(name) <= MAX_NAME_LENGTH or any(
        ord(character) < 0x21 or 0x7F <= ord(character) < 0xA0 for character in name
    ):
        raise InvalidResourceError("named-name", "a named resource name is 1 to 159 visible characters")
    text = f"{kind}:{name}"
    if len(text) > MAX_NAMED_LENGTH:
        raise InvalidResourceError("named-length", "a named resource is at most 200 characters")
    return text


def parse_resource_key(text: str) -> ResourceKey:
    """Parse and validate the text form of a resource; raises ``InvalidResourceError``."""
    kind, separator, rest = text.partition(":")
    if not separator:
        raise InvalidResourceError("key", "a resource key starts with its kind and ':'")
    if kind == "item":
        if not is_human_id(rest):
            raise InvalidResourceError("item", "an item key names a work item id such as T-ihu5cyodam75")
        return ResourceKey("item", rest)
    if kind == "activity":
        if prefix_of(rest) != "act":
            raise InvalidResourceError("activity", "an activity key names an act_ id")
        return ResourceKey("activity", rest)
    if kind == "named":
        named_kind, colon, name = rest.partition(":")
        if not colon:
            raise InvalidResourceError("named", "a named key is named:<kind>:<name>")
        return ResourceKey("named", validate_named_resource(named_kind, name))
    if kind == "doc":
        normalized = normalize_document_uri(rest)
        if normalized != rest:
            raise InvalidResourceError("doc", "a document key holds the normalized URI")
        return ResourceKey("doc", rest)
    if kind == "path":
        source, at, scoped = rest.partition("@")
        branch_scope, colon, pattern = scoped.partition(":")
        if not at or not colon or prefix_of(source) != "src":
            raise InvalidResourceError("path", "a path key is path:<src_ id>@<branch scope>:<pattern>")
        try:
            parse_pattern(branch_scope, branch=True)
            parse_pattern(pattern)
        except InvalidPatternError as error:
            raise InvalidResourceError("path", error.detail) from error
        return ResourceKey("path", pattern, source=source, branch_scope=branch_scope)
    raise InvalidResourceError("kind", "the resource kind is one of path, doc, named, item, activity")


def format_resource_key(resource: ResourceKey) -> str:
    """The text form of a resource key."""
    if resource.kind == "path":
        return f"path:{resource.source}@{resource.branch_scope}:{resource.value}"
    return f"{resource.kind}:{resource.value}"
