"""The rules of one ``baton watch`` observation (ADR 0039, R47): which observation is an edit someone else's claim can
be in the way of, the document a synced folder's path maps to (R43.5), the desktop notification's fixed words, and
the journal payloads of ``watch.observed`` and ``claim.conflict_observed`` (contracts/events.md).

An observation never grants, denies, blocks or reverts anything (D76): these rules only decide what is recorded
and what is said.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from baton_protocol.ids import InvalidTypeIdError, decode
from baton_protocol.paths import InvalidPathError, validate_wire_path
from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.shared.web.representation import rfc3339_moment

EDITS = frozenset({"saved", "created", "renamed", "deleted"})
"""What a person or an agent did to the file; ``metadata_changed`` is only attributes or a change time moving."""
SESSION_SIGNALS = frozenset({"agent_report", "agent_claim"})
"""The only signals that name a session (D76)."""
UNATTRIBUTED = "unattributed"
NOTIFICATION_LIMIT = 200
_SLOT = 60  # each of the two name slots, so the fixed words always fit the 200 characters


@dataclass(frozen=True, slots=True)
class Observation:
    """One ``WatchObservation`` of the contract, validated."""

    index: int
    client_seq: int
    source_id: uuid.UUID
    event: str
    path: str
    signal: str
    from_path: str | None = None
    content_hash: str | None = None
    size: int | None = None
    placeholder: bool = False
    session_id: uuid.UUID | None = None
    client_time: dt.datetime | None = None
    outage: bool = False

    @property
    def is_edit(self) -> bool:
        """A save, creation, rename or deletion by someone on this device: what a claim of another member can be in
        the way of. A placeholder's change and a sync client's are the cloud's copy arriving, not an edit here."""
        return self.event in EDITS and not self.placeholder and self.signal != "sync_client"

    def attributed(self, session_live_on_device: bool) -> Observation:
        """The observation as baton records it: a named session stays only when it is a live session of the member
        on this device (D76); otherwise the save is "person or unattributed process on <device>"."""
        if self.session_id is None or session_live_on_device:
            return self
        return Observation(
            self.index,
            self.client_seq,
            self.source_id,
            self.event,
            self.path,
            UNATTRIBUTED,
            self.from_path,
            self.content_hash,
            self.size,
            self.placeholder,
            None,
            self.client_time,
            self.outage,
        )


def observation(index: int, body: Mapping[str, Any]) -> Observation:
    """A validated observation of the batch at ``index``: wire paths (claims.md), a rename's old path, and a session
    only with a signal that names one. The model already checked the types and enums."""
    pointer = f"/observations/{index}"
    path = _wire(str(body["path"]), f"{pointer}/path")
    event = str(body["event"])
    from_path = body.get("from_path")
    if event == "renamed" and not isinstance(from_path, str):
        raise ValidationFailed("A rename names its old path.", errors=[(f"{pointer}/from_path", "required")])
    if from_path is not None and event != "renamed":
        raise ValidationFailed("Only a rename has an old path.", errors=[(f"{pointer}/from_path", "only for renamed")])
    signal = str(body["signal"])
    session = body.get("session")
    if session is not None and signal not in SESSION_SIGNALS:
        raise ValidationFailed(
            "Only agent_report and agent_claim name a session.", errors=[(f"{pointer}/session", "signal")]
        )
    try:
        source_id = decode(str(body["source"]), "src")
        session_id = decode(str(session), "ses") if session is not None else None
    except InvalidTypeIdError as error:
        raise ValidationFailed("An id is not valid.", errors=[(pointer, str(error))]) from error
    client_time = body.get("client_time")
    return Observation(
        index=index,
        client_seq=int(body["client_seq"]),
        source_id=source_id,
        event=event,
        path=path,
        signal=signal,
        from_path=_wire(from_path, f"{pointer}/from_path") if isinstance(from_path, str) else None,
        content_hash=body.get("content_hash"),
        size=body.get("size"),
        placeholder=bool(body.get("placeholder", False)),
        session_id=session_id,
        client_time=_time(client_time),
        outage=bool(body.get("outage", False)),
    )


def _time(value: object) -> dt.datetime | None:
    """The client's time, information only (the contract's date-time, read by ``rfc3339_moment``); one that names
    no moment is left out."""
    return rfc3339_moment(value) if isinstance(value, str) else None


def _wire(path: str, pointer: str) -> str:
    try:
        return validate_wire_path(path)
    except InvalidPathError as error:
        raise ValidationFailed(error.detail, errors=[(pointer, error.reason)], slug=ProblemType.INVALID_PATH) from error


def document_uri(base_uri: str, path: str) -> str:
    """The document a synced folder's path is (R43.5, D75): the library's address, then each path segment
    percent-encoded, as the library names it (``Shared%20Documents/eu-study.docx``)."""
    return base_uri.rstrip("/") + "/" + "/".join(quote(segment, safe="") for segment in path.split("/"))


def notification(holder: str, mode: str, path: str) -> str:
    """The desktop notification of one conflict: baton's fixed words, the holder and the path through
    ``sanitize_inline`` (ADR 0039 threats: no reason text, no injection through a name)."""
    who = sanitize_inline(holder, _SLOT) or "another member"
    where = sanitize_inline(path, _SLOT)
    text = f"baton: {who} holds {where} ({mode} claim); your save is recorded, nothing was blocked."
    return text[:NOTIFICATION_LIMIT]


def holder_notice(observer: str, path: str) -> str:
    """The holder's notice and inbox line: who saved what inside their claim, in baton's fixed words."""
    who = sanitize_inline(observer, _SLOT) or "another member"
    return f"baton: {who} saved {sanitize_inline(path, _SLOT)} inside your claim (seen by baton watch)"


def observed_payload(seen: Observation, device_id: uuid.UUID) -> dict[str, Any]:
    """``watch.observed`` (contracts/events.md): paths, hash, size and signal; never contents."""
    payload: dict[str, Any] = {
        "device": device_id,
        "event": seen.event,
        "path": seen.path,
        "placeholder": seen.placeholder,
        "signal": seen.signal,
    }
    if seen.from_path is not None:
        payload["from_path"] = seen.from_path
    if seen.content_hash is not None:
        payload["content_hash"] = seen.content_hash
    if seen.size is not None:
        payload["size"] = seen.size
    if seen.session_id is not None:
        payload["session"] = seen.session_id
    return payload


def conflict_payload(seen: Observation, device_id: uuid.UUID, observer_member: uuid.UUID) -> dict[str, Any]:
    """``claim.conflict_observed`` (contracts/events.md): the watched save, the device and who saw it."""
    return {"path": seen.path, "device": device_id, "signal": seen.signal, "observer_member": observer_member}
