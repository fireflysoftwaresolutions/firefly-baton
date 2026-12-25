"""Nodes and relations of the trace graph (ADR 0012): typed references ``<type>:<id>`` and W3C PROV relations.

A node's id is the form the API shows: a TypeID (``session:ses_…``), a devkit human id (``item:T-…``,
``plan:P-…``), a requirement anchor (``requirement:P-…#R4.3``), a git object id (``commit:<sha>``,
``file:<blob hash>``), or for a cited source outside baton (a web page, a DOI) the SHA-256 of its normalized key
(``uri:<64 hex digits>``, ADR 0032), since a URI can be longer than a node id may be. Every edge is checked against
the endpoint table of ADR 0012 before it is written, so a context cannot record a relation between nodes it does not
connect.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pyfly.domain import ValueObject

from baton_protocol.ids import encode, is_human_id, is_typeid
from baton_protocol.paths import InvalidPathError, normalize_document_uri, validate_wire_path
from baton_server.shared.kernel.errors import ValidationFailed

REF_LIMIT: Final = 300


class NodeType(StrEnum):
    INITIATIVE = "initiative"
    PLAN = "plan"
    REQUIREMENT = "requirement"
    ITEM = "item"
    ACTIVITY = "activity"
    STEP = "step"
    RUN = "run"
    SESSION = "session"
    AGENT = "agent"
    DEVICE = "device"
    MEMBER = "member"
    RESULT = "result"
    COMMIT = "commit"
    RELEASE = "release"
    DEPLOYMENT = "deployment"
    DOCUMENT = "document"
    FILE = "file"
    CHECK = "check"
    APPROVAL = "approval"
    DECISION = "decision"
    HANDOFF = "handoff"
    CLAIM = "claim"
    SERVICE_ACCOUNT = "service_account"
    PROJECT = "project"
    FINDING = "finding"
    CITATION = "citation"
    URI = "uri"


class Relation(StrEnum):
    WAS_GENERATED_BY = "wasGeneratedBy"
    USED = "used"
    WAS_ASSOCIATED_WITH = "wasAssociatedWith"
    ACTED_ON_BEHALF_OF = "actedOnBehalfOf"
    WAS_ATTRIBUTED_TO = "wasAttributedTo"
    WAS_DERIVED_FROM = "wasDerivedFrom"
    WAS_INFORMED_BY = "wasInformedBy"
    IMPLEMENTS = "baton:implements"
    PART_OF = "baton:partOf"
    CHECKS = "baton:checks"
    APPROVES = "baton:approves"
    DECIDES = "baton:decides"
    CARRIES = "baton:carries"
    RAN_ON = "baton:ranOn"
    RETRACTS = "baton:retracts"
    WAS_QUOTED_FROM = "wasQuotedFrom"
    HAD_PRIMARY_SOURCE = "hadPrimarySource"
    CITES = "baton:cites"


class Direction(StrEnum):
    UP = "up"
    """From the start toward what caused it: along the edges that leave the start (result → activity → item)."""
    DOWN = "down"
    """From the start toward what it caused: along the edges that arrive at it (item ← activity ← result), and from
    each node of that work to who did it (``WHO_NODES``): an activity to its agent, a result to its session and
    person, an agent to its person (R34.2). Who did it is where that branch ends: the other work of a session, an
    agent or a person is not what the start caused."""
    BOTH = "both"


WHO_NODES: Final = frozenset({NodeType.SESSION, NodeType.AGENT, NodeType.MEMBER})
"""Who did the work a walk down reaches (R34.2): the sessions, agents and people."""


# Nodes a result stands for, by its kind (results.result_node picks one).
RESULT_NODES: Final = frozenset(
    {
        NodeType.RESULT,
        NodeType.COMMIT,
        NodeType.RELEASE,
        NodeType.DEPLOYMENT,
        NodeType.DOCUMENT,
        NodeType.FILE,
        NodeType.FINDING,
    }
)
# What a citation quotes from: a source outside baton, or a result (a document, dataset version or analysis).
SOURCE_NODES: Final = RESULT_NODES | {NodeType.URI}

_TYPEID_PREFIX: Final = {
    NodeType.INITIATIVE: "ini",
    NodeType.ACTIVITY: "act",
    NodeType.STEP: "stp",
    NodeType.RUN: "run",
    NodeType.SESSION: "ses",
    NodeType.AGENT: "agt",
    NodeType.DEVICE: "dev",
    NodeType.MEMBER: "mbr",
    NodeType.RESULT: "res",
    NodeType.RELEASE: "res",
    NodeType.DEPLOYMENT: "res",
    NodeType.DOCUMENT: "res",
    NodeType.CHECK: "chk",
    NodeType.APPROVAL: "apr",
    NodeType.DECISION: "dec",
    NodeType.HANDOFF: "hof",
    NodeType.CLAIM: "clm",
    NodeType.SERVICE_ACCOUNT: "sva",
    NodeType.PROJECT: "prj",
    NodeType.FINDING: "res",
    NodeType.CITATION: "cit",
}
_GIT_OBJECT: Final = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_SHA256: Final = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_PREFIX: Final = re.compile(r"^[0-9a-f]{7,64}$")
_ANCHOR: Final = re.compile(r"^(R[0-9]{1,4}(\.[0-9]{1,4}){0,3}|AC-[0-9]{1,5})$")

# ADR 0012, "Edges": the node types each relation connects, from → to.
_ENDPOINTS: Final[dict[Relation, tuple[tuple[frozenset[NodeType], frozenset[NodeType]], ...]]] = {
    Relation.WAS_GENERATED_BY: ((RESULT_NODES, frozenset({NodeType.ACTIVITY, NodeType.STEP, NodeType.SESSION})),),
    Relation.USED: (
        (
            frozenset({NodeType.ACTIVITY, NodeType.STEP}),
            RESULT_NODES | {NodeType.PLAN, NodeType.REQUIREMENT, NodeType.ITEM},
        ),
    ),
    Relation.WAS_ASSOCIATED_WITH: ((frozenset({NodeType.ACTIVITY, NodeType.SESSION}), frozenset({NodeType.AGENT})),),
    Relation.ACTED_ON_BEHALF_OF: (
        (frozenset({NodeType.AGENT, NodeType.SERVICE_ACCOUNT}), frozenset({NodeType.MEMBER})),
    ),
    Relation.WAS_ATTRIBUTED_TO: ((RESULT_NODES, frozenset({NodeType.MEMBER})),),
    Relation.WAS_DERIVED_FROM: ((RESULT_NODES, RESULT_NODES),),
    Relation.WAS_INFORMED_BY: ((frozenset({NodeType.ACTIVITY, NodeType.SESSION}), frozenset({NodeType.HANDOFF})),),
    Relation.IMPLEMENTS: ((frozenset({NodeType.ITEM}), frozenset({NodeType.REQUIREMENT, NodeType.PLAN})),),
    Relation.PART_OF: (
        (frozenset({NodeType.ITEM}), frozenset({NodeType.INITIATIVE, NodeType.ITEM})),
        (frozenset({NodeType.ACTIVITY}), frozenset({NodeType.ITEM})),
        (frozenset({NodeType.STEP}), frozenset({NodeType.RUN})),
        # A run is part of its item and of its plan (R26.9; ADR 0012 as amended for D1014).
        (frozenset({NodeType.RUN}), frozenset({NodeType.ITEM, NodeType.PLAN})),
        # A result that names a work item but no activity (a reported merge) is part of that item.
        (RESULT_NODES, frozenset({NodeType.ITEM})),
    ),
    Relation.CHECKS: ((frozenset({NodeType.CHECK}), RESULT_NODES),),
    Relation.APPROVES: (
        (frozenset({NodeType.APPROVAL}), RESULT_NODES | {NodeType.STEP, NodeType.PLAN, NodeType.ITEM}),
    ),
    Relation.DECIDES: (
        (frozenset({NodeType.DECISION}), frozenset({NodeType.RUN, NodeType.ITEM, NodeType.PLAN, NodeType.PROJECT})),
    ),
    Relation.CARRIES: ((frozenset({NodeType.HANDOFF}), frozenset({NodeType.CLAIM, NodeType.ITEM, NodeType.RUN})),),
    Relation.RAN_ON: ((frozenset({NodeType.SESSION}), frozenset({NodeType.DEVICE})),),
    # ADR 0032: a finding cites its citations; each citation was quoted from its source; the first is the primary.
    Relation.CITES: ((frozenset({NodeType.FINDING}), frozenset({NodeType.CITATION})),),
    Relation.WAS_QUOTED_FROM: ((frozenset({NodeType.CITATION}), SOURCE_NODES),),
    Relation.HAD_PRIMARY_SOURCE: ((frozenset({NodeType.FINDING}), SOURCE_NODES),),
}

# What a person may link by hand (createTraceLink); every other relation is written by the fact that makes it.
EXPLICIT_RELATIONS: Final = frozenset({Relation.USED, Relation.IMPLEMENTS, Relation.PART_OF, Relation.WAS_DERIVED_FROM})


def _invalid(pointer: str, message: str) -> ValidationFailed:
    return ValidationFailed(message, errors=[(pointer, "invalid node")])


def source_key(*, uri: str | None = None, doi: str | None = None) -> str:
    """The key of a source outside baton: its normalized URI (ADR 0031), or ``doi:`` and the DOI in lowercase (DOIs
    are case insensitive). It is what ``citations.target_key`` holds and what a ``uri`` node is the hash of."""
    if doi is not None:
        return f"doi:{doi.strip().lower()}"
    if uri is None:
        raise ValueError("a source outside baton has a URI or a DOI")
    return normalize_document_uri(uri)


@dataclass(frozen=True, slots=True)
class NodeRef(ValueObject):
    """``<type>:<id>``, the way the API and the ``trace_edges`` columns name a node."""

    type: NodeType
    id: str

    def __str__(self) -> str:
        return f"{self.type.value}:{self.id}"

    @classmethod
    def of(cls, node_type: NodeType, record_id: uuid.UUID) -> NodeRef:
        """The node of a record with a TypeID (``NodeRef.of(NodeType.SESSION, uuid)`` → ``session:ses_…``)."""
        prefix = _TYPEID_PREFIX.get(node_type)
        if prefix is None:
            raise ValueError(f"{node_type.value} nodes are not named by a TypeID")
        return cls(node_type, encode(prefix, record_id))

    @classmethod
    def source(cls, key: str) -> NodeRef:
        """The ``uri`` node of a source outside baton: the SHA-256 of its key (``source_key``)."""
        return cls(NodeType.URI, hashlib.sha256(key.encode("utf-8")).hexdigest())

    @classmethod
    def item(cls, human_id: str) -> NodeRef:
        return cls.parse(f"item:{human_id}")

    @classmethod
    def plan(cls, human_id: str, anchor: str | None = None) -> NodeRef:
        if anchor is None:
            return cls.parse(f"plan:{human_id}")
        return cls.parse(f"requirement:{human_id}#{anchor}")

    @classmethod
    def parse(cls, text: str, *, pointer: str = "/node") -> NodeRef:
        """A node reference; 422 ``validation`` for an unknown type or an id that does not fit it."""
        if len(text) > REF_LIMIT or ":" not in text:
            raise _invalid(pointer, "A node is <type>:<id>, at most 300 characters.")
        kind, _, node_id = text.partition(":")
        try:
            node_type = NodeType(kind)
        except ValueError as error:
            raise _invalid(pointer, f"{kind} is not a node type of the trace graph.") from error
        if not _fits(node_type, node_id):
            raise _invalid(pointer, f"{node_id} is not the id of a {node_type.value}.")
        return cls(node_type, node_id)

    @property
    def is_result(self) -> bool:
        return self.type in RESULT_NODES


def _fits(node_type: NodeType, node_id: str) -> bool:
    prefix = _TYPEID_PREFIX.get(node_type)
    if prefix is not None:
        return is_typeid(node_id, prefix)
    match node_type:
        case NodeType.PLAN:
            return is_human_id(node_id, "P")
        case NodeType.ITEM:
            return is_human_id(node_id)  # any item type's prefix, never a plan's or a lesson's
        case NodeType.REQUIREMENT:
            plan, _, anchor = node_id.partition("#")
            return is_human_id(plan, "P") and _ANCHOR.match(anchor) is not None
        case NodeType.URI:
            return _SHA256.match(node_id) is not None
        case _:  # commit and file: a git object id
            return _GIT_OBJECT.match(node_id) is not None


@dataclass(frozen=True, slots=True)
class WalkStart(ValueObject):
    """Where a walk starts: a node, or what the ledger resolves to result nodes first (R34.3).

    ``commit:<7 to 64 hex digits>`` names a commit by a prefix of its SHA; ``path:<path>`` the file results recorded
    for a repository-relative path; ``uri:<a URI>`` or ``uri:doi:<a DOI>`` the node of that cited source (R44.6).
    Every other reference is a node as it is.
    """

    node: NodeRef | None = None
    commit_prefix: str | None = None
    path: str | None = None

    @classmethod
    def parse(cls, text: str) -> WalkStart:
        kind, separator, value = text.partition(":")
        if separator and kind == "path":
            try:
                return cls(path=validate_wire_path(value))
            except InvalidPathError as error:
                raise _invalid("/node", "path:<path> takes a repository-relative path.") from error
        if separator and kind == NodeType.COMMIT.value and _GIT_OBJECT.match(value) is None:
            if _COMMIT_PREFIX.match(value) is None:
                raise _invalid("/node", "commit:<sha> takes 7 to 64 hexadecimal digits.")
            return cls(commit_prefix=value)
        if separator and kind == NodeType.URI.value and _SHA256.match(value) is None:
            doi = value.removeprefix("doi:") if value.startswith("doi:") else None
            try:
                return cls(node=NodeRef.source(source_key(uri=None if doi else value, doi=doi)))
            except ValueError as error:
                raise _invalid("/node", "uri:<uri> takes an absolute URI with a host, or doi:<doi>.") from error
        return cls(node=NodeRef.parse(text))


def check_edge(from_ref: NodeRef, relation: Relation, to_ref: NodeRef) -> None:
    """Refuse an edge ADR 0012 does not define (422 ``validation``, pointing at the relation)."""
    for sources, targets in _ENDPOINTS.get(relation, ()):
        if from_ref.type in sources and to_ref.type in targets:
            return
    raise ValidationFailed(
        f"{relation.value} does not link a {from_ref.type.value} to a {to_ref.type.value}.",
        errors=[("/relation", "not between these node types")],
    )
