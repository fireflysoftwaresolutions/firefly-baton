"""Who a sign-in links to or lets join an organization (ADR 0049 decisions 3 and 5, R61.6, R61.9).

A sign-in whose identity (provider, issuer and subject) links to a member is that member. Otherwise the person joins
the organization as role ``member`` only through, in this order:

1. an open invitation that names their email, accepted with the kind's verified email through a provider the
   organization accepts (its own when on; the deployment provider while it does not require its own);
2. a verified domain whose join an admin turned on, for the kind's verified email in exactly that domain (never a
   subdomain; for Google Workspace also ``hd`` equal to it);
3. a mapped group of the organization's own provider present in the ID token.

Anyone else joins nothing. Email never links a sign-in to an existing member (AC-376).
"""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum

from pyfly.domain import ValueObject

from baton_server.identity.domain.providers import CheckedIdentity, GroupsState, ProviderKind

_ASCII_UPPER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


class JoinRoute(StrEnum):
    """``IdentityProviderTest.would.join`` and how the journal says someone joined; ``linked`` is an existing member."""

    LINKED = "linked"
    INVITATION = "invitation"
    DOMAIN = "domain"
    GROUP = "group"
    NOBODY = "nobody"


@dataclass(frozen=True, slots=True)
class Joining(ValueObject):
    route: JoinRoute
    member_id: uuid.UUID | None = None
    invitation_id: uuid.UUID | None = None
    domain: str | None = None


def email_key(email: str | None) -> str | None:
    """The one form emails are compared in (ADR 0052 decision 3, D342): the whole address trimmed, NFC and
    case-folded; None for an empty one. Invitations, joins and the member check all compare through it."""
    if email is None:
        return None
    key = unicodedata.normalize("NFC", email.strip()).casefold()
    return key or None


def email_domain(email: str | None) -> str | None:
    """The domain of an email in the form verified domains are kept in, or None.

    NFC first; ASCII letters lowercased; a label with other characters becomes its A-label (``xn--`` and Punycode of
    the label as given). A Unicode domain therefore matches a verified domain only in its exact lowercase form: two
    different names never compare equal (no case folding beyond ASCII, no compatibility mapping), so a lookalike
    fails closed instead of joining.
    """
    if email is None or email.count("@") != 1:
        return None
    domain = unicodedata.normalize("NFC", email.rsplit("@", 1)[1]).translate(_ASCII_UPPER).rstrip(".")
    labels: list[str] = []
    for label in domain.split("."):
        if not label:
            return None
        if label.isascii():
            if not all(ch.isalnum() or ch == "-" for ch in label) or label.startswith("-") or label.endswith("-"):
                return None
            labels.append(label)
        else:
            try:
                labels.append("xn--" + label.encode("punycode").decode("ascii"))
            except UnicodeError:
                return None
        if len(labels[-1]) > 63:
            return None
    form = ".".join(labels)
    return form if len(labels) >= 2 and len(form) <= 253 else None


def joining(
    identity: CheckedIdentity,
    *,
    linked_member_id: uuid.UUID | None,
    invitation_id: uuid.UUID | None,
    provider_accepted: bool,
    joinable_domains: Collection[str],
    mapped_groups: Collection[str],
    organizations_own_provider: bool,
) -> Joining:
    """How ``identity`` gets into the organization.

    ``invitation_id`` is the open invitation the caller found for the identity's verified email (never for an
    unverified one); ``provider_accepted`` whether the organization accepts sign-ins through this provider now;
    ``joinable_domains`` the organization's verified domains with join on, in their kept form; ``mapped_groups``
    the group values of the organization's own provider's mappings; ``organizations_own_provider`` whether this
    sign-in came through that provider (mappings never apply to the deployment provider's groups).
    """
    if linked_member_id is not None:
        return Joining(JoinRoute.LINKED, member_id=linked_member_id)
    verified = identity.verified_email
    if not provider_accepted:
        return Joining(JoinRoute.NOBODY)
    if invitation_id is not None and verified is not None:
        return Joining(JoinRoute.INVITATION, invitation_id=invitation_id)
    domain = email_domain(verified)
    hosted_ok = identity.kind is not ProviderKind.GOOGLE_WORKSPACE or identity.hosted_domain == domain
    if domain is not None and domain in joinable_domains and hosted_ok:
        return Joining(JoinRoute.DOMAIN, domain=domain)
    if (
        organizations_own_provider
        and identity.groups_state is GroupsState.PRESENT
        and identity.groups is not None
        and any(group in mapped_groups for group in identity.groups)
    ):
        return Joining(JoinRoute.GROUP)
    return Joining(JoinRoute.NOBODY)
