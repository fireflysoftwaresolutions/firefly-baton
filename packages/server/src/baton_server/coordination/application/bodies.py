"""Coordination's answers as the contract's bodies: ``Claim``, ``Conflict``, ``ClaimOutcome``, ``CheckResult``,
``ClaimPage`` and ``ClaimsMap``. Plain functions of the views, without a request or a web type, so REST, the MCP tools
and the contexts that embed claims (presence) render exactly the same body (R11.3).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.coordination.application.claims_map import ClaimsMapView
from baton_server.coordination.application.views import CheckView, ClaimView, ConflictView, OutcomeView
from baton_server.coordination.domain.claims import Claim, ClaimState, ResourceKind
from baton_server.coordination.domain.claims_map import BUILT_FROM, MapNode
from baton_server.coordination.domain.resources import Overlap, PartScheme
from baton_server.shared.kernel.pagination import Page
from baton_server.shared.kernel.text import frame

REASON_LIMIT = 500


def time_or_none(moment: dt.datetime | None) -> str | None:
    return format_time(moment) if moment is not None else None


def typeid_or_none(prefix: str, value: Any) -> str | None:
    return encode(prefix, value) if value is not None else None


def authored_text(text: str, author: Mapping[str, Any] | None, *, limit: int) -> dict[str, Any]:
    """The contract's ``AuthoredText``: the text as written, its author's ``MemberRef``, and the frame agents read."""
    name = str(author["display_name"]) if author is not None and "display_name" in author else "unknown"
    return {
        "text": text,
        "author": dict(author) if author is not None else None,
        "framed": frame(text, name, None, limit),
    }


def seconds(moment: dt.datetime | None, now: dt.datetime) -> dict[str, Any] | None:
    """The contract's ``Seconds``: a server time and the seconds left, so clients never compare clocks (R4.1)."""
    if moment is None:
        return None
    return {"at": format_time(moment), "seconds_remaining": max(0, int((moment - now).total_seconds()))}


def _part_body(claim: Claim) -> dict[str, Any] | None:
    """The ``PartSelector`` of a part claim from its canonical value (a text quote keeps only its scheme)."""
    part = claim.part
    if part is None:
        return None
    body: dict[str, Any] = {"scheme": part.scheme.value}
    name, _, value = part.value.partition("=")
    if part.scheme is PartScheme.RANGE:
        sheet, _, cells = part.value.rpartition("!")
        body.update(sheet=sheet, range=cells)
    elif part.scheme is PartScheme.HEADING and name == "path":
        body["path"] = [text.replace("%2F", "/") for text in value.split("/")]
    elif part.scheme is PartScheme.PAGE:
        start, _, end = value.partition("-")
        body["pages"] = start if start == end else value
    elif part.scheme is PartScheme.SHEET and name == "sheet":
        body["sheet"] = value
    elif part.scheme is not PartScheme.TEXT_QUOTE:
        body["id"] = value
    if part.label is not None:
        body["label"] = part.label
    return body


def resource_body(claim: Claim, item_human_id: str | None) -> dict[str, Any]:
    """The ``ResourceRef`` of a claim: exactly the fields of its kind."""
    body: dict[str, Any] = {"kind": claim.kind.value}
    if claim.kind is ResourceKind.PATH:
        body["source"] = encode("src", claim.source_id) if claim.source_id is not None else None
        body["patterns"] = [pattern.text for pattern in claim.patterns]
        body["branches"] = claim.branch_scope.pattern if claim.branch_scope is not None else "**"
    elif claim.kind in (ResourceKind.DOC, ResourceKind.DOC_PART):
        uri = claim.doc_display_uri or claim.doc_uri or ""
        body["uri" if "://" in uri else "document"] = uri
        if claim.kind is ResourceKind.DOC_PART:
            body["part"] = _part_body(claim)
    elif claim.kind is ResourceKind.DATASET:
        dataset = claim.dataset
        if dataset is not None:
            body["dataset"] = {
                "namespace": dataset.namespace,
                "name": dataset.name,
                "partition": [{"key": key, "value": value} for key, value in dataset.partition],
            }
    elif claim.kind is ResourceKind.NAMED:
        body["named"] = claim.named_key
    elif claim.kind is ResourceKind.ITEM:
        body["item"] = item_human_id
    elif claim.activity_id is not None:
        body["activity"] = encode("act", claim.activity_id)
    return {key: value for key, value in body.items() if value is not None}


def _reason(view: ClaimView) -> dict[str, Any] | None:
    reason = view.claim.reason
    if reason is None:
        return None
    return authored_text(reason.text, view.reason_author, limit=REASON_LIMIT)


def _source(view: ClaimView) -> dict[str, Any] | None:
    """``Claim.source``: as ``BoardCard.source``, the id, kind and name of the source the project binds."""
    source = view.source
    if source is None or source.name is None:
        return None
    return {"id": encode("src", source.id), "kind": source.kind, "name": source.name}


def _requested_at(claim: Claim) -> dt.datetime:
    """When the claim was asked for (ADR 0046): the queue entry's time for one that waited, the grant's for one
    granted at once (the same decision), else the request's."""
    return claim.queued_at or claim.granted_at or claim.requested_at


def claim_body(view: ClaimView) -> dict[str, Any]:
    """The contract's ``Claim``."""
    claim, now = view.claim, view.now
    live = claim.state in (ClaimState.GRANTED, ClaimState.WAITING)
    return {
        "id": encode("clm", claim.id),
        "resource": resource_body(claim, view.item_human_id),
        "resource_key": claim.resource_key(),
        "source": _source(view),
        "mode": claim.mode.value,
        "state": claim.state.value,
        "lease_class": claim.lease_class.value,
        "holder": dict(view.holder),
        "parked_from_handoff": typeid_or_none("hof", claim.parked_from_handoff_id) if view.show_parked_from else None,
        "reason": _reason(view),
        "fencing_token": claim.fencing_token,
        "requested_at": time_or_none(_requested_at(claim)),
        "granted_at": time_or_none(claim.granted_at),
        "lease_end": seconds(claim.effective_end(), now) if claim.state is ClaimState.GRANTED else None,
        "hold_until": seconds(claim.hold_until, now) if live else None,
        "queue_position": view.queue_position,
        "queue_length": view.queue_length,
        "wait_until": time_or_none(claim.wait_until) if claim.state is ClaimState.WAITING else None,
        "linked_branch": claim.linked_branch,
        "carried_by": typeid_or_none("hof", claim.carried_by_handoff_id),
        "ended_at": time_or_none(claim.ended_at),
        "ended_reason": claim.ended_reason,
        "successor": typeid_or_none("clm", claim.successor_claim_id),
        "auto": claim.auto,
        "project": typeid_or_none("prj", claim.project_id),
        "enforcement": claim.enforcement.value,
    }


def conflict_body(conflict: ConflictView) -> dict[str, Any]:
    """The contract's ``Conflict``: one conflicting or listed claim (R6.1)."""
    view = conflict.view
    claim = view.claim
    body: dict[str, Any] = {
        "claim": encode("clm", claim.id),
        "holder": dict(view.holder),
        "mode": claim.mode.value,
        "patterns": [pattern.text for pattern in claim.patterns] or [claim.resource_key()],
        "reason": _reason(view),
        "granted_at": format_time(claim.granted_at or claim.requested_at),
        "lease_end": seconds(claim.effective_end() or view.now, view.now),
        "lease_class": claim.lease_class.value,  # parked: reserved for the holder member's next session (D65)
        "queue_length": view.queue_length,
        "parked_project": dict(view.parked_project) if view.parked_project is not None else None,
        "carried_by": dict(view.carried_by) if view.carried_by is not None else None,
    }
    if conflict.overlap is Overlap.POSSIBLE:
        body["overlap"] = "possible"
    return body


def outcome_body(view: OutcomeView) -> dict[str, Any]:
    """The contract's ``ClaimOutcome``."""
    return {
        "outcome": view.outcome,
        "claim": claim_body(view.claim),
        "conflicts": [conflict_body(conflict) for conflict in view.conflicts],
        "listed": [conflict_body(conflict) for conflict in view.listed],
        "options": list(view.options),
        "would_be_position": view.would_be_position,
        "text": view.text,
    }


def check_body(view: CheckView) -> dict[str, Any]:
    """The contract's ``CheckResult``."""
    return {
        "results": [
            {
                "path": result.path,
                "resource": resource_body(result.resource, None) if result.resource is not None else None,
                "status": result.status,
                "conflicts": [conflict_body(conflict) for conflict in result.conflicts],
                "granted": {"claim": encode("clm", result.granted[0]), "fencing_token": result.granted[1]}
                if result.granted is not None
                else None,
            }
            for result in view.results
        ],
        "lost": [
            {
                "claim": encode("clm", lost.claim_id),
                "reason": lost.reason,
                "at": format_time(lost.at),
                "new_holder": dict(lost.new_holder) if lost.new_holder is not None else None,
                "free": lost.free,
            }
            for lost in view.lost
        ],
        "decision": view.decision,
        "enforcement": view.enforcement,
        "text": view.text,
    }


def page_body(page: Page[ClaimView]) -> dict[str, Any]:
    """The contract's ``ClaimPage``."""
    return {"items": [claim_body(view) for view in page.items], "next_cursor": page.next_cursor}


def claims_body(views: Sequence[ClaimView]) -> list[dict[str, Any]]:
    return [claim_body(view) for view in views]


def _map_claim(view: ClaimView) -> dict[str, Any]:
    """A claim on a node of the claims map: a held claim until its effective end, a waiting one until it stops
    waiting."""
    claim = view.claim
    end = claim.effective_end() if claim.state is ClaimState.GRANTED else claim.wait_until
    return {
        "claim": encode("clm", claim.id),
        "mode": claim.mode.value,
        "holder": dict(view.holder),
        "lease_end": seconds(end or view.now, view.now),
        "queue_length": view.queue_length,
    }


def _map_node(node: MapNode, view: ClaimsMapView) -> dict[str, Any]:
    return {
        "path": node.path,
        "kind": node.kind.value,
        "claims": [_map_claim(view.claims[claim.id]) for claim in node.claims if claim.id in view.claims],
        "children": node.children,
        "recently_touched_at": format_time(node.touched_at) if node.touched_at is not None else None,
        "recently_touched_by": dict(view.touched_by[node.key]) if node.key in view.touched_by else None,
    }


def claims_map_body(view: ClaimsMapView) -> dict[str, Any]:
    """The contract's ``ClaimsMap``."""
    return {
        "project": encode("prj", view.project_id),
        "source": encode("src", view.source_id),
        "root": view.root,
        "root_claims": [_map_claim(view.claims[claim.id]) for claim in view.root_claims if claim.id in view.claims],
        "nodes": [_map_node(node, view) for node in view.nodes],
        "next_cursor": view.next_cursor,
        "built_from": BUILT_FROM,
    }
