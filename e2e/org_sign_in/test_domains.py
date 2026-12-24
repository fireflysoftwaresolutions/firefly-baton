"""An organization claims email domains it registered, never a public suffix itself (R61.5; ADR 0049 decision 14,
D361).

A suffix of the public suffix list (``co.uk``, ``github.io``) is where anyone registers names: an organization that
verified one would route every email under it to its provider. ``addVerifiedDomain`` refuses it in every form a
person types it (the case, Unicode before its IDNA A-label, a wildcard rule's names), and claims a name registered
under it.
"""

from __future__ import annotations

import pytest

from e2e.org_sign_in.world import REASON, Organization

SUFFIX_MESSAGE = "A public suffix such as co.uk or github.io cannot be claimed; claim a name registered under it."


def claimed(organization: Organization) -> list[str]:
    settings = organization.admin.api.call("getSignInSettings").expect(200).json()
    return sorted(str(item["domain"]) for item in settings["domains"])


# Each form a person may type a suffix in. One deployment serves them all: a refusal claims nothing.
SUFFIXES = (
    "co.uk",  # a country's second level
    "github.io",  # a private suffix: each user's pages are their own site
    " CO.UK ",  # the same suffix, typed in capitals with spaces
    "anything.ck",  # matched by the wildcard rule *.ck
    "公司.cn",  # a Unicode suffix, looked up as its A-label
    "xn--55qx5d.cn",  # the same suffix typed as its A-label
)


@pytest.mark.criteria("AC-383")
def test_a_public_suffix_itself_cannot_be_claimed(acme_org: Organization) -> None:
    api = acme_org.admin.api
    answers = {
        suffix: api.call("addVerifiedDomain", body={"domain": suffix, "join": False, "reason": REASON})
        for suffix in SUFFIXES
    }

    assert {suffix: (answer.status, answer.body["detail"]) for suffix, answer in answers.items()} == dict.fromkeys(
        SUFFIXES, (422, SUFFIX_MESSAGE)
    )
    assert claimed(acme_org) == []


@pytest.mark.criteria("AC-383")
def test_a_name_registered_under_a_suffix_is_claimed(acme_org: Organization) -> None:
    """``acme.co.uk`` sits under ``co.uk``; ``www.ck`` is the exception rule ``!www.ck`` to the wildcard ``*.ck``."""
    api = acme_org.admin.api
    for domain in ("acme.co.uk", "www.ck"):
        api.call("addVerifiedDomain", body={"domain": domain, "join": False, "reason": REASON}).expect(201)

    assert claimed(acme_org) == ["acme.co.uk", "www.ck"]
