"""Which template checks a playbook drops (ADR 0034 decision 4, D760): a check on a result kind is kept only by a step
that asks for the same kind of check on the same result kind, at the template's minimum or more."""

from baton_server.registry.domain.procedures import DroppedCheck, dropped_requirements

TEMPLATE = {"required_checks": [{"kind": "peer_review", "on": "document_version", "min": 2}]}
DROPPED = [DroppedCheck("document", "peer_review", "document_version")]


def playbook(*checks: dict[str, object]) -> dict[str, object]:
    return {"steps": [{"key": "write", "checks": []}, {"key": "review", "checks": list(checks)}]}


def test_a_peer_review_on_another_result_kind_or_below_the_minimum_drops_the_templates() -> None:
    """AC-275 (in part: the API's rule; the console's editor does not name the problem): a peer review on the outline,
    or once where the template asks for two, does not keep the document template's peer review."""
    on_the_outline = playbook({"kind": "peer_review", "on": "outline", "min": 2})
    once = playbook({"kind": "peer_review", "on": "document_version", "min": 1})

    assert dropped_requirements(on_the_outline, TEMPLATE, "document") == DROPPED
    assert dropped_requirements(once, TEMPLATE, "document") == DROPPED
    assert DROPPED[0].problem == (
        "/steps",
        "the document template requires a peer_review check on document_version: no step asks for it",
    )


def test_a_peer_review_on_the_document_version_at_the_minimum_or_more_keeps_it() -> None:
    twice = playbook({"kind": "peer_review", "on": "document_version", "min": 2})
    thrice = playbook({"kind": "peer_review", "on": "document_version", "min": 3})

    assert (dropped_requirements(twice, TEMPLATE, "document"), dropped_requirements(thrice, TEMPLATE, "document")) == (
        [],
        [],
    )


def test_a_template_check_on_no_result_kind_needs_no_step() -> None:
    """It joins the steps that end the work whatever the playbook says (D760)."""
    anywhere = {"required_checks": [{"kind": "peer_review", "min": 1}]}

    assert dropped_requirements(playbook(), anywhere, "analysis") == []
