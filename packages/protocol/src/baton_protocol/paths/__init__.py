"""Paths, claim patterns and resource keys, shared by the server, the CLI and the hooks.

The normative rules are docs/architecture/claims.md and ADR 0006 and 0022. Standard library only.
"""

from baton_protocol.paths.documents import document_authority, documents_overlap, normalize_document_uri
from baton_protocol.paths.errors import InvalidPathError, InvalidPatternError, InvalidResourceError, PathRuleError
from baton_protocol.paths.overlap import SEGMENT_WILDCARD, covers, glob_matches, globs_overlap, keys_overlap
from baton_protocol.paths.patterns import Pattern, parse_pattern
from baton_protocol.paths.remotes import normalize_remote
from baton_protocol.paths.resources import (
    ResourceKey,
    ResourceKind,
    format_resource_key,
    parse_resource_key,
    validate_named_resource,
)
from baton_protocol.paths.wire import ancestor_keys, path_key, to_wire_path, validate_wire_path

__all__ = [
    "SEGMENT_WILDCARD",
    "InvalidPathError",
    "InvalidPatternError",
    "InvalidResourceError",
    "PathRuleError",
    "Pattern",
    "ResourceKey",
    "ResourceKind",
    "ancestor_keys",
    "covers",
    "document_authority",
    "documents_overlap",
    "format_resource_key",
    "glob_matches",
    "globs_overlap",
    "keys_overlap",
    "normalize_document_uri",
    "normalize_remote",
    "parse_pattern",
    "parse_resource_key",
    "path_key",
    "to_wire_path",
    "validate_named_resource",
    "validate_wire_path",
]
