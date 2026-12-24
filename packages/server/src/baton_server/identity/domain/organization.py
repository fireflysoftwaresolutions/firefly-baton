"""The organization, its teams, members and invitations, and the rules that protect them (overview, "Identity and
access"): surface switches (D31), the last admin (C-BE-09), team leads, single-use invitations (C-BE-04) and the
merge of an import placeholder into a member (R32.3)."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.errors import Conflict, Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.principal import OrgRole, Surface
from baton_server.shared.kernel.text import is_hidden, sanitize_inline, sanitize_slot

__all__ = [
    "SURFACE_ADMINS",
    "Member",
    "MemberKind",
    "MemberStatus",
    "Organization",
    "SurfaceContact",
    "TeamRole",
    "contact_text",
    "require_bootstrap_allowed",
    "require_reason",
    "valid_time_zone",
    "with_final_period",
]

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
REASON_MIN = 10


class SurfaceContact(StrEnum):
    """Whom a ``surface-disabled`` refusal names to an active member's agent (R38.25, D521)."""

    NOBODY = "nobody"
    ADMINS = "admins"
    TEXT = "text"


SURFACE_ADMINS = 3
"""The admins the setting ``admins`` names at most (EC-157)."""
CONTACT_TEXT_LIMIT = 200
_REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
"""``SurfaceContact.text`` of the contract refuses anywhere a control, a format character (bidirectional controls,
zero-width characters, the byte order mark, soft hyphen, invisible operators, tags), a surrogate, a private-use or
unassigned code point, a line or paragraph separator, and every other code point ``is_hidden`` names (variation
selectors, fillers); markup such as ``<b>`` is plain text in its slot and stays (D604)."""


def _refused_in_text(character: str) -> bool:
    return unicodedata.category(character) in _REFUSED_CATEGORIES or is_hidden(character)


FINAL_MARKS = frozenset(".!?…")
"""A contact text that ends in one of these gets no period of its own (D572); only the last character counts (D576)."""
SURFACE_NAMES = {
    Surface.CHATGPT_APP: "ChatGPT is",
    Surface.CLAUDE_CONNECTORS: "Claude connectors are",
    Surface.API_TOKENS: "API and SDK tokens are",
}
"""The first sentence of a ``surface-disabled`` refusal names the surface as people do (AC-169, D555)."""


def contact_text(sent: str) -> str:
    """The whom-to-ask text an admin sent, as stored: the spaces (U+0020) at either end removed and nothing else,
    then 1 to 200 characters that keep ``SurfaceContact.text``'s rules, with no white space (``str.isspace``) at either
    end; 422 ``validation`` otherwise (AC-445, EC-164, EC-165)."""
    text = sent.strip(" ")
    if (
        not 1 <= len(text) <= CONTACT_TEXT_LIMIT
        or text[0].isspace()
        or text[-1].isspace()
        or any(_refused_in_text(character) for character in text)
    ):
        raise ValidationFailed(
            "The contact text is 1 to 200 characters on one line, with no control, hidden or bidirectional character.",
            errors=[("/surface_contact/text", "format")],
        )
    return text


def with_final_period(text: str) -> str:
    """``text`` ending a sentence: a period added unless its last character already ends one (D572, D576)."""
    return text if text[-1:] in FINAL_MARKS else f"{text}."


def _contact(setting: SurfaceContact, text: str | None) -> tuple[SurfaceContact, str | None]:
    if setting is SurfaceContact.TEXT:
        if text is None:
            raise ValidationFailed("The setting text needs a text.", errors=[("/surface_contact/text", "missing")])
        return setting, contact_text(text)
    if text is not None:
        raise ValidationFailed(
            "Only the setting text takes a text.", errors=[("/surface_contact/text", "only with setting text")]
        )
    return setting, None


def require_reason(reason: str | None, *, minimum: int = REASON_MIN, maximum: int = 2000) -> str:
    """Changes of scope need a reason of at least 10 characters (R21, R23)."""
    text = (reason or "").strip()
    if len(text) < minimum or len(text) > maximum:
        raise ValidationFailed(
            f"A reason of {minimum} to {maximum} characters is required.",
            errors=[("/reason", "missing or too short")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return text


@dataclass(slots=True, eq=False)
class Organization(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored organization has its id
    slug: str
    name: str
    default_team_id: uuid.UUID
    created_at: dt.datetime
    retention_months: int = 13
    legal_hold: bool = False
    stale_end_minutes: int = 60
    idle_after_minutes: int = 15
    member_auto_join_group: str | None = None
    privacy_notice: dict[str, str] | None = None
    surfaces: dict[Surface, bool] = field(
        default_factory=lambda: {
            Surface.CLAUDE_CONNECTORS: False,
            Surface.CHATGPT_APP: False,
            Surface.API_TOKENS: False,
        }
    )
    version: int = 1
    time_zone: str | None = None
    """The organization's IANA time zone for due dates of projects that name none (D148); None means UTC."""
    take_requests_per_person: int = 10
    take_requests_per_agent: int = 3
    distribution_units: int = 500
    surface_contact: SurfaceContact = SurfaceContact.NOBODY
    surface_contact_text: str | None = None
    """Set exactly when ``surface_contact`` is ``text``: trimmed, as the admin wrote it otherwise (D572)."""

    @classmethod
    def found(
        cls, *, org_id: uuid.UUID, slug: str, name: str, default_team_id: uuid.UUID, now: dt.datetime
    ) -> tuple[Organization, list[EntryDraft]]:
        if not _SLUG.match(slug):
            raise ValidationFailed("A slug is 2 to 63 lowercase letters, digits or '-'.", errors=[("/slug", "format")])
        title = " ".join(name.split())
        if not 1 <= len(title) <= 200:
            raise ValidationFailed("A name is 1 to 200 characters.", errors=[("/name", "length")])
        organization = cls(id=org_id, slug=slug, name=title, default_team_id=default_team_id, created_at=now)
        return organization, [EntryDraft("org.created", "org", org_id, {"slug": slug})]

    def surface_enabled(self, surface: Surface) -> bool:
        """Local devices and the console are always on; each switchable family is off by default (D31)."""
        if not surface.switchable:
            return True
        return self.surfaces.get(surface, False)

    def require_surface(self, surface: Surface) -> None:
        if not self.surface_enabled(surface):
            raise Forbidden(
                f"{SURFACE_NAMES[surface]} turned off for {sanitize_inline(self.name)}.",
                slug=ProblemType.SURFACE_DISABLED,
                extensions={"surface": surface.value},
            )

    def shown_contact(self) -> tuple[SurfaceContact, str | None]:
        """The setting and text a ``surface-disabled`` refusal shows (``Problem.contact``): the text plain in its slot
        (``sanitize_slot``), as the sentence shows it; a text with nothing left to show is shown as nobody's setting,
        as the sentence is (EC-158)."""
        if self.surface_contact is not SurfaceContact.TEXT:
            return self.surface_contact, None
        text = sanitize_slot(self.surface_contact_text or "", CONTACT_TEXT_LIMIT)
        if not text.strip():
            return SurfaceContact.NOBODY, None
        return SurfaceContact.TEXT, text

    def whom_to_ask(self, admin_names: Sequence[str]) -> str:
        """The sentence that ends a ``surface-disabled`` refusal to an active member (R38.25), each part plain text
        in its slot (ADR 0026). ``admin_names`` are the active admins read at this refusal (D577), first by display
        name; with none, or with a text that has nothing left to show, the sentence is nobody's (EC-158)."""
        name = sanitize_inline(self.name)
        setting, text = self.shown_contact()
        if text is not None:
            return f"{name} says whom to ask: {with_final_period(text)}"
        if setting is SurfaceContact.ADMINS and admin_names:
            names = ", ".join(sanitize_inline(admin) for admin in admin_names[:SURFACE_ADMINS])
            return f"Ask an admin of {name} to switch it on: {names}."
        return f"Ask an admin of {name}; the console lists them."

    def change(
        self,
        *,
        reason: str,
        name: str | None = None,
        retention_months: int | None = None,
        stale_end_minutes: int | None = None,
        idle_after_minutes: int | None = None,
        member_auto_join_group: str | object | None = ...,
        surfaces: dict[Surface, bool] | None = None,
        legal_hold: bool | None = None,
        legal_hold_reason: str | None = None,
        privacy_notice: dict[str, str] | None = None,
        surface_contact: tuple[SurfaceContact, str | None] | None = None,
        author_member_id: uuid.UUID | None = None,
    ) -> list[EntryDraft]:
        """Apply an update; one entry for the settings, one per surface switch, one for a legal hold change.
        ``surface_contact`` is the setting and its text as sent; it is checked before anything changes."""
        require_reason(reason)
        contact = _contact(*surface_contact) if surface_contact is not None else None
        changed: list[str] = []
        settings: dict[str, int | None] = {}
        texts: list[TextField] = []
        if name is not None and name != self.name:
            title = " ".join(name.split())
            if not 1 <= len(title) <= 200:
                raise ValidationFailed("A name is 1 to 200 characters.", errors=[("/name", "length")])
            self.name = title
            changed.append("name")
        for attribute, value, low, high in (
            ("retention_months", retention_months, 3, 120),
            ("stale_end_minutes", stale_end_minutes, 15, 1440),
            ("idle_after_minutes", idle_after_minutes, 5, 240),
        ):
            if value is None or value == getattr(self, attribute):
                continue
            if not low <= value <= high:
                raise ValidationFailed(f"{attribute} is {low} to {high}.", errors=[(f"/{attribute}", "out of range")])
            setattr(self, attribute, value)
            changed.append(attribute)
            settings[attribute] = value
        if member_auto_join_group is not ... and member_auto_join_group != self.member_auto_join_group:
            group = member_auto_join_group if isinstance(member_auto_join_group, str) else None
            self.member_auto_join_group = group
            changed.append("member_auto_join_group")
        if privacy_notice is not None and privacy_notice != self.privacy_notice:
            self.privacy_notice = dict(privacy_notice)
            changed.append("privacy_notice")
        contact_payload: dict[str, str] = {}
        if contact is not None and contact != (self.surface_contact, self.surface_contact_text):
            self.surface_contact, self.surface_contact_text = contact
            changed.append("surface_contact")
            contact_payload["surface_contact"] = self.surface_contact.value
            if self.surface_contact_text is not None:
                texts.append(TextField("surface_contact_text", self.surface_contact_text, author_member_id))
        events: list[EntryDraft] = []
        reason_text = TextField("reason", reason, author_member_id)
        if changed:
            self.version += 1
            events.append(
                EntryDraft(
                    "org.settings_changed",
                    "org",
                    self.id,
                    {
                        "changed": changed,
                        "retention_months": settings.get("retention_months"),
                        "stale_end_minutes": settings.get("stale_end_minutes"),
                        "idle_after_minutes": settings.get("idle_after_minutes"),
                        **contact_payload,
                    },
                    (reason_text, *texts),
                )
            )
        for surface, enabled in sorted((surfaces or {}).items()):
            if not surface.switchable:
                raise ValidationFailed(
                    "Only connector, app and API surfaces can be switched.", errors=[("/surfaces", surface.value)]
                )
            if self.surfaces.get(surface, False) == enabled:
                continue
            self.surfaces[surface] = enabled
            if not changed:
                self.version += 1
                changed.append("surfaces")
            events.append(
                EntryDraft(
                    "org.surface_changed",
                    "org",
                    self.id,
                    {"surface": surface.value, "enabled": enabled},
                    (reason_text,),
                )
            )
        if legal_hold is not None and legal_hold != self.legal_hold:
            self.legal_hold = legal_hold
            if not changed:
                self.version += 1
            hold_reason = require_reason(legal_hold_reason or reason, minimum=1, maximum=500)
            events.append(
                EntryDraft(
                    "org.legal_hold_set" if legal_hold else "org.legal_hold_released",
                    "org",
                    self.id,
                    {},
                    (TextField("reason", hold_reason, author_member_id),),
                )
            )
        return events


class MemberStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DEACTIVATED = "deactivated"
    ERASED = "erased"


class MemberKind(StrEnum):
    PERSON = "person"
    PLACEHOLDER = "placeholder"


@dataclass(slots=True, eq=False)
class Member(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored member has its id
    kind: MemberKind
    status: MemberStatus
    org_role: OrgRole
    display_name: str
    created_at: dt.datetime
    email: str | None = None
    oidc_issuer: str | None = None
    oidc_subject: str | None = None
    time_zone: str = "UTC"
    placeholder_identity: str | None = None
    deactivated_at: dt.datetime | None = None
    merged_into_member_id: uuid.UUID | None = None
    version: int = 1
    capacity: int = 5
    erased_at: dt.datetime | None = None
    pseudonym_no: int | None = None

    @property
    def active(self) -> bool:
        return self.status is MemberStatus.ACTIVE

    def require_active(self) -> None:
        if not self.active:
            raise Forbidden("The membership is not active.", slug=ProblemType.MEMBERSHIP_INACTIVE)

    def change_role(self, role: OrgRole, *, active_admins: int) -> list[EntryDraft]:
        if role is self.org_role:
            return []
        if self.org_role is OrgRole.ADMIN and active_admins <= 1:
            raise Forbidden("The last active admin cannot be demoted.")
        self.org_role = role
        self.version += 1
        return [EntryDraft("member.role_changed", "member", self.id, {"org_role": role.value})]

    def deactivate(
        self,
        *,
        now: dt.datetime,
        successor_id: uuid.UUID | None,
        handoff_id: uuid.UUID | None,
        active_admins: int,
    ) -> list[EntryDraft]:
        """The member leaves, their work going to ``successor_id`` as the handoff ``handoff_id``. Both are None only
        for a deactivation applied again after a restore whose successor the restored database does not hold: then
        nothing is handed over."""
        if self.status is not MemberStatus.ACTIVE:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "Only an active member can be deactivated.")
        if self.org_role is OrgRole.ADMIN and active_admins <= 1:
            raise Forbidden("The last active admin cannot be removed.")
        if successor_id == self.id:
            raise ValidationFailed("A successor is another member.", errors=[("/successor", "self")])
        if (successor_id is None) != (handoff_id is None):
            raise ValueError("a deactivation names a successor and its handoff, or neither")
        self.status = MemberStatus.DEACTIVATED
        self.deactivated_at = now
        self.version += 1
        payload = {
            "successor": str(successor_id) if successor_id is not None else None,
            "handoff": str(handoff_id) if handoff_id is not None else None,
        }
        return [EntryDraft("member.deactivated", "member", self.id, payload)]

    def reactivate(self) -> list[EntryDraft]:
        if self.status is not MemberStatus.DEACTIVATED:
            raise Conflict(ProblemType.TRANSITION_NOT_ALLOWED, "Only a deactivated member can be reactivated.")
        self.status = MemberStatus.ACTIVE
        self.deactivated_at = None
        self.version += 1
        return [EntryDraft("member.reactivated", "member", self.id, {})]

    @property
    def former(self) -> bool:
        """Shown as a former member: deactivated, erased or merged into another member."""
        return self.status in (MemberStatus.DEACTIVATED, MemberStatus.ERASED) or self.merged_into_member_id is not None

    def change_profile(self, *, display_name: str | None = None, time_zone: str | None = None) -> bool:
        """A member's own name and time zone (updateMember); True when something changed."""
        changed = False
        if display_name is not None:
            name = " ".join(display_name.split())
            if not 1 <= len(name) <= 120:
                raise ValidationFailed("A display name is 1 to 120 characters.", errors=[("/display_name", "length")])
            if name != self.display_name:
                self.display_name, changed = name, True
        if time_zone is not None:
            zone = valid_time_zone(time_zone)
            if zone != self.time_zone:
                self.time_zone, changed = zone, True
        if changed:
            self.version += 1
        return changed

    def set_capacity(self, capacity: int) -> bool:
        """A person's capacity (1 to 50, R59.5); True when it changed. Who may set it is the caller's check."""
        if not 1 <= capacity <= 50:
            raise ValidationFailed("capacity is 1 to 50.", errors=[("/capacity", "range")])
        if capacity == self.capacity:
            return False
        self.capacity = capacity
        self.version += 1
        return True

    def capabilities_changed(self) -> None:
        """The person's capabilities live in their own rows; the member's version still moves, so its ETag does."""
        self.version += 1

    def erase(self, *, pseudonym_no: int, now: dt.datetime) -> None:
        """An approved erasure (ADR 0016): the name becomes ``former member <n>``, the email and the sign-in identity
        go, and the status is ``erased``. The ``member.erased`` entry is written by the caller, with the count of
        texts erased."""
        if self.status is MemberStatus.ERASED:
            raise TransitionNotAllowed("member", self.status.value, "erase", [])
        if pseudonym_no < 1:
            raise ValueError("a pseudonym number starts at 1")
        self.display_name = f"former member {pseudonym_no}"
        self.email = None
        self.oidc_issuer = None
        self.oidc_subject = None
        if self.kind is MemberKind.PLACEHOLDER:
            self.placeholder_identity = f"erased:{pseudonym_no}"
        self.status = MemberStatus.ERASED
        self.erased_at = now
        self.pseudonym_no = pseudonym_no
        self.version += 1

    def merge_into(self, target: Member) -> list[EntryDraft]:
        """An import placeholder becomes part of an active person (R32.3); it cannot be undone."""
        if self.kind is not MemberKind.PLACEHOLDER or self.merged_into_member_id is not None:
            raise TransitionNotAllowed("member", self.kind.value, "merge", [])
        if target.kind is not MemberKind.PERSON or not target.active or target.org_id != self.org_id:
            raise TransitionNotAllowed("member", f"{target.kind.value} {target.status.value}", "receive a merge", [])
        self.merged_into_member_id = target.id
        self.status = MemberStatus.DEACTIVATED
        self.version += 1
        return [EntryDraft("member.merged", "member", self.id, {"into": str(target.id)})]


def valid_time_zone(value: str) -> str:
    """An IANA time zone name the server knows (``Europe/Madrid``, ``UTC``)."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    zone = value.strip()
    if not 1 <= len(zone) <= 60 or ".." in zone or zone.startswith("/"):
        raise ValidationFailed("time_zone is an IANA time zone.", errors=[("/time_zone", "unknown")])
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValidationFailed("time_zone is an IANA time zone.", errors=[("/time_zone", "unknown")]) from None
    return zone


def require_bootstrap_allowed(existing_organizations: int, *, allow_additional: bool) -> None:
    """``baton-server bootstrap`` refuses when any organization exists (C-BE-09)."""
    if existing_organizations > 0 and not allow_additional:
        raise Forbidden("An organization exists already; bootstrap runs once per deployment.")
