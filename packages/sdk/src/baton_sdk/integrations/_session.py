"""One baton session for an agent built on a host SDK: the CLI hooks' endpoints, answers and offline policy.

The helpers for the Claude Agent SDK and the OpenAI Agents SDK both sit on :class:`BatonAgentSession`, which talks to
baton exactly as the CLI hooks do (contracts/hooks.md):

- ``startSession`` with the device or delegated token, once, as a ``SessionStartRequest`` whose ``host_kind`` names
  the SDK (``claude-agent-sdk`` or ``openai-agents-sdk``) and whose ``hooks`` is ``active``;
- ``postSessionEvent`` with canonical ``HookEvent`` objects (``turn.start``, ``edit.intent``, ``edit.done``,
  ``turn.end``, ``agent.start``, ``agent.stop``) and the session token, each with its own client sequence and the
  idempotency key ``<session>:<seq>``;
- ``endSession`` once, with the reason ``host_end``.

A start that issues no session token (a delegated token's session, which has no device) leaves the start token to
act in the session it opened (contracts/mcp.md "Sessions"), so its events and its end go with that token.

What the agent sees is the server's text only (``HookAnswer.text`` and the briefing, which the server frames), plus
the fixed offline texts below; tool arguments, file contents and prompts are never sent (C-DX-07) and never echoed.

While baton cannot be reached the session follows the project's cached policy, as the CLI does (R8.10): fail open
(allow, warn on the first action and then at most every 10 minutes), or fail closed for edits of paths that need a
claim and are not exempt. After a failure it rests for 30 seconds before it calls baton again. Unlike the CLI it
keeps no outage buffer: events during an outage are not replayed.

The client is synchronous (httpx); the host adapters call it from a worker thread, and a lock keeps the sequence and
the held claims consistent when the host runs hooks in parallel.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

import httpx

from baton_protocol.hooks import (
    Client,
    Done,
    HeldToken,
    HookEvent,
    Host,
    HostKind,
    Outcome,
    PathEntry,
    PathOp,
    Repo,
    Tool,
    ToolKind,
)
from baton_protocol.hooks.parse import ParseContext, wire_paths
from baton_protocol.paths import PathRuleError, Pattern, parse_pattern, path_key, validate_wire_path
from baton_sdk.client import BatonClient
from baton_sdk.models import HookEvent as WireHookEvent
from baton_sdk.models import SessionEnd, SessionStartRequest, SessionStartRequestRepo, WorkPlaceWrite
from baton_sdk.transport import BatonProblemError, BatonUnavailableError, RetryPolicy

SdkHost = Literal["claude-agent-sdk", "openai-agents-sdk"]
Decision = Literal["allow", "warn", "deny"]

START_TIMEOUT = httpx.Timeout(3.0, connect=0.5)
EVENT_TIMEOUT = httpx.Timeout(1.5, connect=0.5)
"""The CLI hooks' network budgets: 3 seconds to start a session, 1.5 seconds per event (NFR-4)."""
REST_SECONDS = 30.0
WARN_EVERY_SECONDS = 600.0
FAIL_OPEN_TEXT = "baton unreachable: working uncoordinated"
REFUSED_TEXT = "baton: the server refused this event ({slug}); working uncoordinated for it"
_EDIT_EVENTS = frozenset({"edit.intent", "edit.done"})
_ONE_CALL = RetryPolicy(attempts=1)


@dataclass(frozen=True, slots=True)
class HookReply:
    """What the host should do with one event: the decision and the text for the model (empty for nothing)."""

    decision: Decision
    text: str


ALLOW = HookReply("allow", "")


class BatonAgentSession:
    """The baton session of one agent run; see the module documentation for what it sends and when.

    ``root`` is the folder the agent's tools work in: tool paths are sent relative to it, and paths outside it are
    never sent. ``place`` (a source and a part) or ``repo`` (git only) says where the session works, as in
    ``SessionStartRequest``. Without either, a session that names its ``project`` works in that project's first bound
    source, where its edits are checked; one that names no project answers ``coordinated: false`` and nothing checks
    its edits.
    """

    def __init__(
        self,
        origin: str,
        token: str,
        *,
        host_kind: SdkHost,
        root: str | os.PathLike[str] | None,
        project: str | None = None,
        place: WorkPlaceWrite | None = None,
        repo: SessionStartRequestRepo | None = None,
        agent_label: str | None = None,
        case_insensitive: bool | None = None,
        transport: httpx.BaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.host_kind: SdkHost = host_kind
        self.root = os.fspath(root) if root is not None else None
        self.project = project
        self._origin = origin
        self._transport = transport
        self._place = place
        self._repo = repo
        self._agent_label = agent_label
        self._case_insensitive = sys.platform in ("darwin", "win32") if case_insensitive is None else case_insensitive
        self._now = monotonic
        self._lock = threading.Lock()
        self._token = token
        self._device = BatonClient(origin, token, timeout=START_TIMEOUT, retry=_ONE_CALL, transport=transport)
        self._events: BatonClient | None = None
        self.session_id: str | None = None
        self.briefing: str | None = None
        self.coordinated = True
        self.policy: Mapping[str, object] | None = None
        self.host_session_id: str | None = None
        self._briefing_due = False
        self._seq = 0
        self._held: dict[str, tuple[str, int]] = {}
        self._pending_text = ""
        self._resting_until: float | None = None
        self._warned_at: float | None = None
        self._ended = False

    # -- lifecycle ---------------------------------------------------------------------------------------------

    @property
    def started(self) -> bool:
        return self.session_id is not None

    def start(self, *, host_session_id: str | None = None, source: str | None = None) -> bool:
        """Open the session (``startSession``); ``False`` when baton cannot be reached, and the session then tries
        again at the first event after the rest. A refusal (a revoked token, a surface that is off) raises
        :class:`BatonProblemError`: it is a setting to fix, not an outage."""
        with self._lock:
            return self._start(host_session_id, source)

    def end(self, *, outcome: str | None = None) -> None:
        """End the session once (``endSession``): its session-bound claims are released. Never raises."""
        with self._lock:
            if self._ended or self.session_id is None or self._events is None:
                self._ended = True
                return
            self._ended = True
            body: SessionEnd = {"reason": "host_end"}
            if outcome:
                body["outcome"] = outcome[:500]
            try:
                self._events.end_session(self.session_id, body)
            except (BatonUnavailableError, BatonProblemError):
                pass  # the lease expires on its own
            finally:
                self._events.close()
                self._device.close()

    def _start(self, host_session_id: str | None, source: str | None) -> bool:
        if self.session_id is not None:
            return True
        self.host_session_id = host_session_id or self.host_session_id
        request: SessionStartRequest = {"host_kind": self.host_kind, "hooks": "active"}
        if self.host_session_id:
            request["host_session_id"] = self.host_session_id[:200]
        if self._agent_label:
            request["agent_label"] = self._agent_label
        if self.project:
            request["project"] = self.project
        if self._place:
            request["place"] = self._place
        if self._repo:
            request["repo"] = self._repo
        if source in ("startup", "resume", "clear", "compact", "fork"):
            request["source"] = source
        try:
            started = self._device.start_session(request)
        except BatonUnavailableError:
            self._rest()
            return False
        self.session_id = started["session"]["id"]
        secret = started.get("session_token")
        token = secret["token"] if secret else self._token
        self._events = BatonClient(
            self._origin, token, timeout=EVENT_TIMEOUT, retry=_ONE_CALL, transport=self._transport
        )
        self.briefing = started["briefing"]["text"] or started["answer"]["text"]
        self._briefing_due = bool(self.briefing)
        self._apply(cast(Mapping[str, object], started["answer"]))
        self._resting_until = None
        return True

    # -- events ------------------------------------------------------------------------------------------------

    def parse_context(self) -> ParseContext:
        """The context a host parser needs for one event: the root, the repository and the next client fields."""
        repo = None
        if self._repo:
            repo = Repo(remote=self._repo.get("remote"), branch=self._repo.get("branch"), head=self._repo.get("head"))
        return ParseContext(
            root=self.root,
            repo=repo,
            client=self._next_client(),
            case_insensitive=self._case_insensitive,
            realpath=os.path.realpath,
            exists=os.path.exists,
        )

    def tool_event(
        self,
        event: Literal["edit.intent", "edit.done"],
        *,
        tool: str,
        kind: ToolKind,
        paths: Iterable[str],
        tool_use_id: str | None,
        outcome: Outcome = "ok",
        event_name: str | None = None,
    ) -> HookEvent:
        """A tool's edit event for hosts without a Claude Code shaped payload; ``paths`` as the tool named them,
        absolute or relative to the root."""
        op: PathOp = "create" if kind == "create" else "delete" if kind == "delete" else "modify"
        context = self.parse_context()
        entries, outside = wire_paths(((path, op) for path in paths), context, cwd=self.root)
        return HookEvent(
            event=event,
            host=self._host(event_name or event, tool_use_id=tool_use_id),
            client=context.client,
            repo=context.repo,
            tool=Tool(name=tool[:200], kind=kind),
            paths=tuple(entries),
            outside_count=outside,
            done=Done(outcome=outcome) if event == "edit.done" else None,
        )

    def turn_event(
        self, event: Literal["turn.start", "turn.end", "agent.start", "agent.stop"], **host: str | None
    ) -> HookEvent:
        """A turn or sub-agent event; ``host`` may carry ``agent_id`` and ``agent_type``."""
        context = self.parse_context()
        return HookEvent(
            event=event,
            host=self._host(event, agent_id=host.get("agent_id"), agent_type=host.get("agent_type")),
            client=context.client,
            repo=context.repo,
        )

    def send(self, event: HookEvent) -> HookReply:
        """Send one event and return what the host should do; never raises for baton's sake."""
        with self._lock:
            return self._send(event)

    def _send(self, event: HookEvent) -> HookReply:
        # A path baton would refuse (too long, a control character) is dropped here, so that it cannot make the
        # server refuse the whole event and let the other paths of the same edit through unchecked.
        event = dataclasses.replace(event, paths=tuple(entry for entry in event.paths if _valid(entry.path)))
        if self._ended or (event.event in _EDIT_EVENTS and not event.paths):
            return ALLOW
        if not self.coordinated:
            return ALLOW
        if self.session_id is None and not self._resting() and not self._start(event.host.session_id, None):
            return self._offline(event)
        if self.session_id is None or self._events is None or self._resting():
            return self._offline(event)
        if not self.coordinated:
            return ALLOW
        if event.event == "edit.intent":
            event = dataclasses.replace(event, held_tokens=self._held_for(event.paths))
        try:
            answer = self._events.post_session_event(
                self.session_id,
                cast(WireHookEvent, event.to_json()),
                idempotency_key=event.client.idempotency_key,
            )
        except BatonUnavailableError:
            self._rest()
            return self._offline(event)
        except BatonProblemError as refused:
            return HookReply("allow", REFUSED_TEXT.format(slug=refused.slug or refused.status))
        fields = cast(Mapping[str, object], answer)
        self._apply(fields)
        return self._reply(event, fields)

    def _reply(self, event: HookEvent, answer: Mapping[str, object]) -> HookReply:
        text = answer.get("text")
        text = text if isinstance(text, str) else ""
        decision = answer.get("decision")
        if event.event == "edit.intent":
            if decision == "deny":
                return HookReply("deny", text)
            if decision == "warn" and text:
                self._pending_text = text
                return HookReply("warn", text)
            return HookReply("allow", text)
        if event.event == "edit.done" and self._pending_text:
            text = f"{self._pending_text}\n{text}" if text else self._pending_text
            self._pending_text = ""
        if event.event == "turn.start" and self._briefing_due and self.briefing:
            self._briefing_due = False
            text = f"{self.briefing}\n{text}" if text else self.briefing
        if event.event not in ("turn.start", "edit.done"):
            return ALLOW
        return HookReply("allow", text)

    def _apply(self, answer: Mapping[str, object]) -> None:
        """Keep what an answer changes locally: lost and granted claims, the policy, coordination."""
        lost = answer.get("lost")
        if isinstance(lost, list):
            gone = {item.get("claim") for item in cast(list[Mapping[str, object]], lost) if isinstance(item, dict)}
            self._held = {path: held for path, held in self._held.items() if held[0] not in gone}
        granted = answer.get("granted")
        if isinstance(granted, list):
            for item in cast(list[Mapping[str, object]], granted):
                path, claim, fencing = item.get("path"), item.get("claim"), item.get("fencing_token")
                if isinstance(path, str) and isinstance(claim, str) and isinstance(fencing, int):
                    self._held[self._key(path)] = (claim, fencing)
        policy = answer.get("policy")
        if isinstance(policy, dict):
            self.policy = cast(Mapping[str, object], policy)
        coordinated = answer.get("coordinated")
        if isinstance(coordinated, bool):
            self.coordinated = coordinated

    def _held_for(self, paths: Sequence[PathEntry]) -> tuple[HeldToken, ...]:
        tokens: dict[str, HeldToken] = {}
        for entry in paths:
            held = self._held.get(self._key(entry.path))
            if held is not None:
                tokens[held[0]] = HeldToken(claim=held[0], fencing_token=held[1])
        return tuple(tokens.values())

    def _key(self, path: str) -> str:
        return path.casefold() if self._case_insensitive else path

    # -- offline -----------------------------------------------------------------------------------------------

    def _rest(self) -> None:
        self._resting_until = self._now() + REST_SECONDS

    def _resting(self) -> bool:
        return self._resting_until is not None and self._now() < self._resting_until

    def _offline(self, event: HookEvent) -> HookReply:
        """The cached policy's answer while baton cannot be reached (the CLI's ``offline_answer``)."""
        policy = self.policy
        if (
            event.event == "edit.intent"
            and policy is not None
            and policy.get("fail") == "closed"
            and _needs_claim(event.paths, policy)
        ):
            contact = policy.get("fail_closed_contact")
            return HookReply(
                "deny",
                f"baton is unreachable and {self.project or 'this project'} requires a claim; edits are paused. "
                f"Ask an admin: {contact if isinstance(contact, str) and contact else 'your baton administrator'}",
            )
        if event.event not in ("turn.start", "edit.intent", "edit.done"):
            return ALLOW
        now = self._now()
        if self._warned_at is None or now - self._warned_at >= WARN_EVERY_SECONDS:
            self._warned_at = now
            return HookReply("allow", FAIL_OPEN_TEXT)
        return ALLOW

    # -- event parts -------------------------------------------------------------------------------------------

    def _next_client(self) -> Client:
        self._seq += 1
        local = self.session_id or f"local-{id(self):x}"
        stamp = dt.datetime.now(dt.UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        return Client(seq=self._seq, idempotency_key=f"{local}:{self._seq}", time=stamp)

    def _host(
        self,
        event_name: str,
        *,
        tool_use_id: str | None = None,
        agent_id: str | None = None,
        agent_type: str | None = None,
    ) -> Host:
        kind: HostKind = "unknown"
        return Host(
            kind=kind,
            detected_by="declared",
            event_name=event_name[:100],
            session_id=(self.host_session_id or self.session_id or f"local-{id(self):x}")[:200],
            tool_use_id=tool_use_id[:200] if tool_use_id else None,
            agent_id=agent_id[:200] if agent_id else None,
            agent_type=agent_type[:200] if agent_type else None,
        )


def _valid(path: str) -> bool:
    try:
        validate_wire_path(path)
    except PathRuleError:
        return False
    return True


def _needs_claim(paths: Sequence[PathEntry], policy: Mapping[str, object]) -> bool:
    """Whether an edit of ``paths`` needs a claim under ``policy``: path claims are needed and a path is not exempt."""
    kinds = policy.get("kinds_needing_claims")
    if not isinstance(kinds, list) or "path" not in kinds:
        return False
    case_sensitive = policy.get("path_case") == "sensitive"
    exempt = _patterns(policy.get("exempt_paths"), case_sensitive)
    return any(
        not any(pattern.covers_path(path_key(entry.path, case_sensitive=case_sensitive)) for pattern in exempt)
        for entry in paths
    )


def _patterns(value: object, case_sensitive: bool) -> list[Pattern]:
    if not isinstance(value, list):
        return []
    patterns: list[Pattern] = []
    for text in cast(list[object], value):
        if isinstance(text, str):
            try:
                patterns.append(parse_pattern(text, case_sensitive=case_sensitive))
            except PathRuleError:
                continue  # an exemption that cannot be read never exempts anything
    return patterns
