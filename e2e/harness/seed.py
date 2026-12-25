"""The demo world of the console, the end-to-end scenarios and the product renders, built on a real server.

Acme at the fixture moment of ``console/e2e/fixtures/world.ts`` and ``docs/design/prototypes/fixture-work.js``:
the EU fee launch project and the Fee pricing study first (research, documents, a sheet, a dataset, findings with
citations, a deck), then Payments (code, a repository). A mixed team of people and their agents, each agent named
with its person; teams with capacity, capabilities and an away period; a plan with an owner and items with
responsible, accountable and the other roles; a board with an item in every state and WIP limits; milestones;
claims on a document's sections, a sheet and a folder; a handoff; inbox requests, a take request among them; and
sessions with places (a source and a part of it, never only a branch).

Everything goes through the public API, as each person: people sign in to the console through Keycloak's real login
form (``console``), devices enroll with the device flow their owner approves in the console, and sessions start with
the device token. Nothing is written to the database; the organization is created by the server's own
``baton-server bootstrap`` command, as the deployment guide does it.

The seed is deterministic and idempotent: every record has a fixed natural key (a name, a title, a host session id),
each step looks for its record first and creates it only when it is missing, so a second run against the same server
changes nothing and says so, and a run that failed halfway is completed by the next one. (A run signs its people in
to the console, and the server keeps each sign-in as a console session of agent ``direct``: that visit is the one
trace a second run leaves.) What the server refuses is reported by operation, never faked.

Run it as a command against a server (``python -m e2e.harness.seed --help``) or as the ``demo_world`` fixture of the
harness's own tests.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from e2e.harness.api import PROBLEM_MEDIA_TYPE, Answer, Api
from e2e.harness.console import Console, Platform, device_login
from e2e.harness.errors import FeatureMissingError
from e2e.harness.keycloak import Keycloak, Person
from e2e.harness.mcp_client import ToolAnswer, connect
from e2e.harness.paths import REPO_ROOT
from e2e.harness.postgres import BatonDatabase, PostgresEndpoint
from e2e.harness.processes import free_port
from e2e.harness.server import BatonServer, ServerSettings, base_environment, bootstrap

OrgRole = Literal["admin", "auditor", "member"]
Outcome = Literal["created", "exists", "refused"]

ORGANIZATION = ("acme", "Acme")
EMAIL_DOMAIN = "acme.example"
ADMIN = "omar"


@dataclass(frozen=True)
class PersonSeed:
    name: str
    org_role: OrgRole
    capabilities: tuple[str, ...] = ()
    capacity: int | None = None

    def email(self) -> str:
        return f"{self.name.split(' ')[0].lower()}@{EMAIL_DOMAIN}"


# console/e2e/fixtures/world.ts ``members``, with the capacities of plan-work.ts ``LOADS``.
PEOPLE: dict[str, PersonSeed] = {
    "omar": PersonSeed("Omar Haddad", "admin"),
    "lea": PersonSeed("Lea Park", "admin", ("writing", "review"), 5),
    "ana": PersonSeed("Ana Ruiz", "member", ("research", "writing", "review"), 5),
    "ben": PersonSeed("Ben Okafor", "member", ("data", "software", "review"), 5),
    "ida": PersonSeed("Ida Novak", "auditor"),
    "cara": PersonSeed("Cara Lind", "member", ("software",), 4),
    "raj": PersonSeed("Raj Mehta", "member", ("software",), 5),
    "tom": PersonSeed("Tom Nguyen", "member", ("writing",)),
}

# world.ts ``teams``: name, then each member with their role.
TEAMS: dict[str, tuple[str, dict[str, Literal["lead", "member"]]]] = {
    "payments": ("Payments", {"lea": "lead", "ana": "member", "ben": "member", "tom": "member"}),
    # The server keeps a lead in every team (removeTeamMember refuses the last one); Cara leads Ledger.
    "ledger": ("Ledger", {"cara": "lead", "raj": "member"}),
}

# Raj is away until Jan 6 (fixture-work.js ``people.raj.away``; work.ts ``away_until`` 2027-01-06).
AWAY: dict[str, tuple[str, str, str]] = {"raj": ("2026-12-23", "2027-01-06", "Winter holiday")}


@dataclass(frozen=True)
class DeviceSeed:
    owner: str
    name: str
    platform: Platform


# The local devices of the people's agents (world.ts sessions, fixture-work.js ``where``).
DEVICES: tuple[DeviceSeed, ...] = (
    DeviceSeed("ana", "ana-mbp", "macos"),
    DeviceSeed("ben", "ben-xps", "windows"),
    DeviceSeed("lea", "lea-mbp", "macos"),
    DeviceSeed("raj", "raj-tp", "linux"),
)


@dataclass(frozen=True)
class AgentSeed:
    """An agent and its person: ``connector`` agents are Claude in claude.ai or ChatGPT, the others run on a device."""

    key: str
    person: str
    label: str
    capabilities: tuple[str, ...]
    capacity: int
    device: str | None = None
    host_kind: str = "mcp:claude-ai"


# plan-work.ts ``AGENTS`` and fixture-work.js ``agents``: every agent names its person.
AGENTS: tuple[AgentSeed, ...] = (
    AgentSeed("ana-claude", "ana", "Claude", ("research", "review", "writing"), 3),
    AgentSeed("lea-cowork", "lea", "Claude Cowork", ("review", "writing"), 3),
    AgentSeed("ana-code", "ana", "Claude Code", ("code", "writing", "review"), 3, "ana-mbp", "claude-code"),
    AgentSeed("ben-codex", "ben", "Codex", ("code", "data", "review"), 3, "ben-xps", "codex"),
    AgentSeed("ben-chatgpt", "ben", "ChatGPT", ("data", "writing"), 3, None, "mcp:chatgpt"),
    AgentSeed("ben-cowork", "ben", "Claude Cowork", ("research", "review", "data"), 3),
    AgentSeed("lea-code", "lea", "Claude Code", ("code", "review"), 3, "lea-mbp", "claude-code"),
    AgentSeed("raj-code", "raj", "Claude Code", ("code", "review"), 3, "raj-tp", "claude-code"),
)


@dataclass(frozen=True)
class SourceSeed:
    key: str
    kind: Literal["git", "documents", "folder", "dataset", "corpus", "uri"]
    url: str
    name: str
    provider: str | None = None


@dataclass(frozen=True)
class ProjectSeed:
    key: str
    name: str
    team: str
    maintainer: str
    tags: tuple[str, ...]
    sources: tuple[SourceSeed, ...]
    milestones: tuple[tuple[str, str], ...]
    priority: str = "normal"
    grants: tuple[tuple[str, Literal["contributor", "maintainer"]], ...] = ()


PRICING_SITE = "https://acme.sharepoint.com/sites/pricing"

# world.ts ``projects`` and project.ts ``bindings``, in the order the console shows them: non-code work first.
PROJECTS: tuple[ProjectSeed, ...] = (
    ProjectSeed(
        "acme/eu-fee-launch",
        "EU fee launch",
        "payments",
        "lea",
        ("research", "writing", "data", "software"),
        (
            SourceSeed("report", "documents", PRICING_SITE, "EU fee report.docx", "sharepoint"),
            SourceSeed("benchmarks", "corpus", "urn:baton:corpus:eu-fee-benchmarks", "EU fee benchmarks"),
            SourceSeed("orders", "dataset", "postgresql://warehouse/sales.orders", "sales.orders", "postgresql"),
            SourceSeed("share", "folder", "urn:baton:folder:pricing-share", "Pricing share", "local"),
            SourceSeed("engine", "git", "https://github.com/acme/fee-engine.git", "acme/fee-engine"),
        ),
        (("Pricing proposal", "2027-01-15"), ("Public launch", "2027-02-02")),
        grants=(("cara", "contributor"), ("raj", "contributor")),
    ),
    ProjectSeed(
        "acme/fee-pricing",
        "Fee pricing study",
        "payments",
        "lea",
        ("research", "data"),
        (
            SourceSeed("study", "documents", f"{PRICING_SITE}/study", "EU fee study.docx", "sharepoint"),
            SourceSeed("sheet", "documents", f"{PRICING_SITE}/sheets", "Fee model.xlsx", "sharepoint"),
            SourceSeed(
                "study-orders", "dataset", "postgresql://warehouse/sales.orders_eu", "sales.orders", "postgresql"
            ),
            SourceSeed("deck", "documents", f"{PRICING_SITE}/decks", "Pricing deck.pptx", "sharepoint"),
        ),
        (("EU pricing proposal", "2027-01-15"),),
    ),
    ProjectSeed(
        "acme/payments",
        "Payments",
        "payments",
        "lea",
        (),
        (SourceSeed("payments", "git", "https://github.com/acme/payments.git", "github.com/acme/payments"),),
        (("Relay", "2027-01-30"),),
        priority="high",
        # Cara of Ledger works in Payments too (world.ts ``ses_cara``): she asks Lea for the ledger export there.
        grants=(("cara", "contributor"),),
    ),
)

Who = tuple[str, str | None] | Literal["team"] | None


@dataclass(frozen=True)
class ItemSeed:
    """One card of work.ts ``SEEDS``: the item, who is responsible, and the state it reaches."""

    title: str
    kind: Literal["research", "writing", "analysis", "software"]
    state: Literal["backlog", "ready", "in_progress", "blocked", "in_review", "done"]
    who: Who
    milestone: str
    due: str | None = None
    priority: Literal["high", "normal", "low"] = "normal"
    labels: tuple[str, ...] = ()
    blocked_by: str | None = None
    take: bool = False
    accountable: str | None = "lea"


ITEMS: tuple[ItemSeed, ...] = (
    ItemSeed(
        "EU fee benchmarks",
        "research",
        "in_progress",
        ("ana", "ana-claude"),
        "Pricing proposal",
        "2027-01-09",
        "high",
        ("benchmarks", "de", "fr"),
    ),
    ItemSeed(
        "Interview two DE acquirers",
        "research",
        "ready",
        ("ana", None),
        "Pricing proposal",
        "2026-12-20",
        labels=("de",),
    ),
    # Nobody yet: Ana asks to take it, and the plan's owner decides (plan-work.ts ``decider_basis: plan_owner``).
    ItemSeed(
        "Source review for FR fees",
        "research",
        "ready",
        None,
        "Pricing proposal",
        labels=("fr",),
        take=True,
        accountable=None,
    ),
    ItemSeed("Desk research", "research", "done", ("ana", "ana-claude"), "Pricing proposal"),
    ItemSeed(
        "3 Fees by country",
        "writing",
        "in_progress",
        ("lea", "lea-cowork"),
        "Pricing proposal",
        "2027-01-09",
        labels=("report",),
    ),
    ItemSeed(
        "2 Market size", "writing", "in_review", ("lea", None), "Pricing proposal", "2027-01-07", labels=("report",)
    ),
    ItemSeed("4 Recommendation", "writing", "ready", "team", "Pricing proposal", "2027-01-14", labels=("report",)),
    ItemSeed("1 Summary", "writing", "done", ("lea", None), "Pricing proposal"),
    ItemSeed(
        "EU fee volumes",
        "analysis",
        "in_progress",
        ("ben", "ben-codex"),
        "Pricing proposal",
        "2027-01-08",
        "high",
        ("volumes",),
    ),
    ItemSeed(
        "Volume check for NL",
        "analysis",
        "in_progress",
        ("ben", None),
        "Pricing proposal",
        "2027-01-10",
        labels=("nl",),
    ),
    ItemSeed("Fee elasticity by segment", "analysis", "backlog", ("ben", None), "Public launch"),
    ItemSeed(
        "Cap EU fees in the fee engine",
        "software",
        "blocked",
        ("cara", None),
        "Public launch",
        "2027-01-15",
        labels=("caps",),
        blocked_by="EU fee volumes",
        accountable="raj",
    ),
    ItemSeed("Fee caps API docs", "writing", "in_review", ("cara", None), "Public launch", "2027-01-16"),
    ItemSeed(
        "Fee cap tests for DE and NL",
        "software",
        "ready",
        ("raj", None),
        "Public launch",
        "2027-01-12",
        labels=("caps", "tests"),
        accountable="raj",
    ),
)

# plan-work.ts ``PLAN_ITEMS``: the items of the EU fee launch plan.
PLAN_TITLE = "EU fee launch plan"
PLAN_ITEMS = (
    "EU fee benchmarks",
    "Source review for FR fees",
    "Interview two DE acquirers",
    "3 Fees by country",
    "4 Recommendation",
    "EU fee volumes",
    "Fee elasticity by segment",
    "Cap EU fees in the fee engine",
    "Fee cap tests for DE and NL",
)
PLAN_BODY = (
    "# EU fee launch\n\nResearch the EU card fees, write the EU fee report, size the volumes from sales.orders, "
    "and cap the fees in the fee engine before the public launch.\n"
)

# What each kind's template asks for (contracts/schemas/item-types/: the required fields and sections).
ITEM_DETAILS: dict[str, dict[str, Any]] = {
    "research": {"description": {"question": "What do card acquirers charge for EU payments, by country?"}},
    "writing": {
        "fields": {
            "audience": "Acme's pricing committee",
            "purpose": "Propose the EU fees for the public launch",
            "document": "https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx",
        }
    },
    "analysis": {"fields": {"dataset": "postgres://warehouse.acme.example:5432/sales.public.orders"}},
    "software": {"description": {"context": "The fee engine caps EU card fees per country."}},
}

TAKE_NOTE = "I have the FR sources open already from the benchmarks."

# work.ts ``columns``: In progress holds at most 3 cards.
WIP_LIMITS = {"in_progress": 3, "in_review": 4}

# The moves from ready to each state (work.ts ``MOVES``).
PATH_TO: dict[str, tuple[str, ...]] = {
    "backlog": ("defer",),
    "ready": (),
    "in_progress": ("start",),
    "blocked": ("start", "block"),
    "in_review": ("start", "submit"),
    "done": ("start", "submit", "done"),
}
STATE_AFTER = {
    "refine": "ready",
    "defer": "backlog",
    "start": "in_progress",
    "block": "blocked",
    "submit": "in_review",
    "done": "done",
}

ITEM_TYPE = {"research": "research", "writing": "writing", "analysis": "analysis", "software": "software"}
CAPABILITY = {"research": "research", "writing": "writing", "analysis": "data", "software": "code"}
SOURCE_OF = {"research": "benchmarks", "writing": "report", "analysis": "orders", "software": "engine"}


@dataclass(frozen=True)
class SessionSeed:
    """A live session of an agent with its place: a source and a part of it."""

    key: str
    agent: str
    project: str
    source: str
    part: tuple[str, str] | None


# world.ts sessions of EU fee launch, the study and Payments, each with its place.
SESSIONS: tuple[SessionSeed, ...] = (
    SessionSeed("ses-raj-tests", "raj-code", "acme/eu-fee-launch", "engine", ("path", "tests/caps/")),
    SessionSeed("ses-lea-cowork", "lea-cowork", "acme/eu-fee-launch", "report", ("document", "EU fee report.docx")),
    SessionSeed("ses-ana-claude", "ana-claude", "acme/eu-fee-launch", "benchmarks", None),
    SessionSeed("ses-ana-drafts", "ana-code", "acme/eu-fee-launch", "share", ("folder", "drafts/")),
    SessionSeed("ses-ben-volumes", "ben-codex", "acme/eu-fee-launch", "orders", ("dataset", "sales.orders")),
    SessionSeed("ses-ben-sheet", "ben-chatgpt", "acme/fee-pricing", "sheet", ("document", "Fee model.xlsx")),
    # The study: Lea's Claude Cowork drafted the market sizing, which she hands to Ben, whose Claude Cowork works in
    # the same document, so the handoff gives its claims to that chat.
    SessionSeed("ses-lea-study", "lea-cowork", "acme/fee-pricing", "study", ("document", "EU fee study.docx")),
    SessionSeed("ses-ben-cowork", "ben-cowork", "acme/fee-pricing", "study", ("document", "EU fee study.docx")),
    SessionSeed("ses-lea-cc", "lea-code", "acme/payments", "payments", ("branch", "feat/export-paging")),
    # Payments: Ana's Claude Code splits the refund handler, and Ben's Codex waits for a file under her claim.
    SessionSeed("ses-ana-refunds", "ana-code", "acme/payments", "payments", ("branch", "feat/refunds")),
    SessionSeed("ses-ben-fees", "ben-codex", "acme/payments", "payments", ("branch", "feat/fees")),
    # Lea's chat in claude.ai reviews the refunds plan: a handoff to her may give its claims to it instead.
    SessionSeed("ses-lea-payments", "lea-cowork", "acme/payments", "payments", None),
)


@dataclass(frozen=True)
class ClaimSeed:
    key: str
    session: str
    resource: dict[str, Any]
    mode: Literal["exclusive", "shared", "intent"]
    reason: str | None
    # A claim that queues behind the one that holds its resource, for as long as the server lets it wait.
    wait: bool = False


# The study's document, by its address in the study's SharePoint library and its provider id: a connector reports
# the pairing, so a claim by the id belongs to that library and the console names the document by it.
STUDY_DOCUMENT = (f"{PRICING_SITE}/study/EU%20fee%20study.docx", "sharepoint:pricing/study/EU%20fee%20study.docx")


def _section(heading: str) -> dict[str, Any]:
    return {
        "kind": "doc_part",
        "document": "sharepoint:pricing/EU-fee-report.docx",
        "uri": f"{PRICING_SITE}/EU fee report.docx",
        "part": {"scheme": "heading", "path": [heading], "label": heading},
    }


# world.ts ``claimSeeds``: two sections of the report, a sheet and a folder.
CLAIMS: tuple[ClaimSeed, ...] = (
    ClaimSeed("market", "ses-lea-cowork", _section("2 Market size"), "exclusive", "Draft the market size section."),
    ClaimSeed("fees", "ses-lea-cowork", _section("3 Fees by country"), "exclusive", "Draft the fees by country."),
    ClaimSeed(
        "sheet",
        "ses-ben-sheet",
        {
            "kind": "doc",
            "document": "sharepoint:pricing/Fee-model.xlsx",
            "uri": f"{PRICING_SITE}/sheets/Fee model.xlsx",
        },
        "exclusive",
        "Update the EU volumes in the fee model.",
    ),
    ClaimSeed(
        "europe",
        "ses-lea-study",
        {
            # By the provider's id, which the study's library knows (STUDY_DOCUMENT), as a connector claims it.
            "kind": "doc_part",
            "document": STUDY_DOCUMENT[1],
            "part": {"scheme": "heading", "path": ["Market sizing", "Europe"], "label": "Market sizing/Europe"},
        },
        "exclusive",
        "market sizing for Europe",
    ),
    ClaimSeed("eu-question", "ses-lea-study", {"kind": "named", "named": "question:eu-fees-de"}, "exclusive", None),
    ClaimSeed(
        "drafts",
        "ses-ana-drafts",
        {"kind": "path", "patterns": ["drafts/**"]},
        "exclusive",
        "Write the interview notes.",
    ),
    # world.ts Payments claims: Ana's refund refactor, which her handoff carries, Ben waiting behind it, and the
    # ledger export Lea's Claude Code holds and Cara asks for.
    ClaimSeed("api", "ses-ana-refunds", {"kind": "path", "patterns": ["src/api/**"]}, "exclusive", "refund refactor"),
    ClaimSeed("refunds-doc", "ses-ana-refunds", {"kind": "path", "patterns": ["docs/refunds.md"]}, "intent", None),
    ClaimSeed(
        "users-wait",
        "ses-ben-fees",
        {"kind": "path", "patterns": ["src/api/users.py"]},
        "exclusive",
        "fee rounding needs the user lookup",
        wait=True,
    ),
    ClaimSeed(
        "export", "ses-lea-cc", {"kind": "path", "patterns": ["src/ledger/export.py"]}, "exclusive", "export paging"
    ),
)


AGENT_BY_KEY = {agent.key: agent for agent in AGENTS}
DEVICE_BY_NAME = {device.name: device for device in DEVICES}
SESSION_BY_KEY = {session.key: session for session in SESSIONS}
LAUNCH, STUDY, PAYMENTS = (project.key for project in PROJECTS)

# The console's four kinds of work (work.ts ``type``), as Acme's own item types: name, id prefix, and the built-in
# type whose template they start from (contracts/schemas/item-types/).
ITEM_TYPES: dict[str, tuple[str, str, str]] = {
    "research": ("Research", "RS", "research"),
    "writing": ("Writing", "DOC", "document"),
    "analysis": ("Analysis", "DAT", "data"),
    "software": ("Software", "F", "feature"),
}
CONTRACT_ITEM_TYPES = REPO_ROOT / "contracts" / "schemas" / "item-types"
TEMPLATE_FIELDS = frozenset(
    {
        "description",
        "fields",
        "sections",
        "done_when",
        "required_checks",
        "required_approvals",
        "result_kinds",
        "procedure",
    }
)

# Consulted and informed on the plan's key items (plan-work.ts roles).
ROLES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "EU fee benchmarks": (("ben",), ("tom",)),
    "EU fee volumes": (("ana",), ("lea",)),
    "Cap EU fees in the fee engine": (("ben",), ("lea",)),
}


@dataclass(frozen=True)
class DoneEvidence:
    """What a done item's template requires before done (its required checks and approvals), as its people give it:
    the producer's result on the item, a passed check by someone independent, and an approval when the template asks
    for one (items.ts ``results``: 1 Summary's approved document version)."""

    kind: Literal["finding", "document_version"]
    producer: str
    details: dict[str, Any]
    check: str
    checker: str
    approver: str | None = None


DONE_EVIDENCE: dict[str, DoneEvidence] = {
    "Desk research": DoneEvidence(
        "finding",
        "ana",
        {
            "statement": "EU card fees differ most for consumer debit cards.",
            "uri": "https://www.ecb.europa.eu/pub/card-fees-2026.html",
            "quote": "consumer debit cards",
        },
        "fact_check",
        "ben",
    ),
    "1 Summary": DoneEvidence(
        "document_version",
        "lea",
        {
            "uri": f"{PRICING_SITE}/EU%20fee%20report.docx",
            "provider_id": "sharepoint:pricing/EU-fee-report.docx",
            "document_version_id": "1",
            "content_hash": hashlib.sha256(b"EU fee report.docx, 1 Summary, version 1").hexdigest(),
        },
        "peer_review",
        "ana",
        approver="cara",
    ),
}


@dataclass(frozen=True)
class HandoffSeed:
    """A handoff a session proposes to a person, Lea unless it names another: the claims it carries, with the
    session's items and runs."""

    session: str
    claims: tuple[str, ...]
    current_state: str
    next_steps: str
    items: tuple[str, ...] = ()
    runs: tuple[str, ...] = ()
    receiver: str = "lea"


# world.ts ``handoffs`` that Lea receives: Ana's drafts of the launch, and Refunds API in Payments.
HANDOFFS: tuple[HandoffSeed, ...] = (
    HandoffSeed(
        "ses-ana-drafts",
        ("drafts",),
        "The interview notes for the two DE acquirers are drafted in drafts/; the second one waits for their answers.",
        "Send the questions to the second acquirer, then fold both interviews into 3 Fees by country.",
        items=("Interview two DE acquirers",),
    ),
    HandoffSeed(
        "ses-ana-refunds",
        ("api", "refunds-doc"),
        "The handler is split into three services; tests for partial refunds are half written.",
        "Finish the partial refund tests, then ask Ben about JPY rounding.",
        items=("Refunds API",),
        runs=("Refunds split",),
    ),
    # world.ts ``hof_study``: Lea hands the market sizing and its question to Ben before her day ends.
    HandoffSeed(
        "ses-lea-study",
        ("europe", "eu-question"),
        "The Europe section has DE and NL drafted; FR waits for the new source.",
        "Answer question:eu-fees-de from sales.orders, then finish Market sizing/Europe.",
        receiver="ben",
    ),
)

# world.ts Payments work: Refunds API, which Ana's Claude Code works on in its run Refunds split.
REFUNDS_ITEM = "Refunds API"
REFUNDS_RUN = "Refunds split"
REFUNDS_SESSION = "ses-ana-refunds"
# Lea's Claude Cowork in the study, which proposes her handoff of the study to Ben.
STUDY_SESSION = "ses-lea-study"


@dataclass(frozen=True)
class RequestSeed:
    sender: str
    kind: Literal["question", "review", "approval", "handoff"]
    text: str
    project: str = LAUNCH
    # The claim a handoff request asks for, by its seed key.
    claim: str | None = None


# world.ts ``requests``: what Lea finds in her inbox besides the take request and the handoffs.
REQUESTS: tuple[RequestSeed, ...] = (
    RequestSeed("ben", "handoff", "Paste the EU volumes table into the fees section."),
    RequestSeed("cara", "review", "Could you review the fee caps API docs before Raj's tests start?"),
    RequestSeed(
        "cara",
        "handoff",
        "Could you hand src/ledger/export.py to me when you reach a stopping point?",
        PAYMENTS,
        claim="export",
    ),
)

# world.ts ``results`` and ``inb_approval``: Ben's Codex commits the JPY fix with two passed checks, and Ben asks Lea
# to approve the commit.
COMMIT_SESSION = "ses-ben-fees"
COMMIT_SHA = "7e8f9a0c1d2e3f40516273849506a7b8c9d0e1f2"
COMMIT_BRANCH = "fix/jpy"
COMMIT_CHECKS = ("uv run pytest", "ruff check")
COMMIT_ASK = "Could you approve commit 7e8f9a0 on fix/jpy? Both checks passed."

# world.ts ``inb_plan`` and plans.ts: Ana's Refunds redesign spec in Payments. Lea approved version 3 (the approval
# writes version 4 with the same body); Ana's version 5 adds partial refunds and asks Lea to approve it.
REFUNDS_SPEC = "Refunds redesign"
REFUNDS_SPEC_PATH = "plans/2026-12-refunds-redesign.md"
# Each version after the first: who writes it and why; Lea's is her approval of the version before it.
REFUNDS_SPEC_REVISIONS: tuple[tuple[str, str], ...] = (
    ("First draft", "ana"),
    ("Requirements for currencies", "ana"),
    ("Retry rule", "ana"),
    ("Ready for approval", "lea"),
    ("Add partial refunds", "ana"),
)
REFUNDS_SPEC_ASK = "Version 5 adds partial refunds (R4.4, AC-12). Could you approve it before Ben\u2019s review?"


def refunds_spec_body(version: int) -> str:
    """The spec as each version wrote it: the currency rule arrives with version 2, the retry rule with version 3 and
    partial refunds with version 5 (version 4, Lea's approval, keeps version 3's body)."""
    lines = [
        "# Refunds redesign",
        "",
        "Refunds today run through one 900-line handler. This spec splits it into three services: refund intake, "
        "currency rules and webhook delivery, so each can be tested and released alone.",
        "",
        "## Requirements",
        "",
        "- R4 Refunds follow the original payment.",
        "- R4.4 A refund never exceeds the captured amount.",
    ]
    if version >= 2:
        lines.append("- R4.3 Refunds keep the original currency, even when the merchant's settlement currency differs.")
    if version >= 5:
        lines.append("- R4.5 Partial refunds are allowed, each with its own reason.")
    lines += ["", "## Acceptance", "", "- [x] AC-12 Refund amounts keep the original currency in every test currency."]
    if version >= 3:
        lines.append("- [ ] AC-13 Webhook retries are idempotent.")
    return "\n".join(lines) + "\n"


RETRIEVED_AT = "2026-12-21T09:20:00Z"
CORPUS: tuple[tuple[str, str], ...] = (
    ("ECB card fee survey 2026", "https://www.ecb.europa.eu/pub/card-fees-2026.html"),
    ("Bundesbank interchange report", "https://www.bundesbank.de/interchange-2026.html"),
    ("Banque de France card costs", "https://www.banque-france.fr/card-costs-2026.html"),
)
FINDINGS: tuple[tuple[str, str, str], ...] = (
    (
        "DE acquirers charge 0.2 % on consumer debit cards.",
        "https://www.bundesbank.de/interchange-2026.html",
        "consumer debit cards at 0.2 %",
    ),
    (
        "NL scheme fees rose 4 % in 2026.",
        "https://www.ecb.europa.eu/pub/card-fees-2026.html",
        "scheme fees in the Netherlands rose by 4 %",
    ),
)
STUDY_RESULTS: tuple[tuple[str, dict[str, Any]], ...] = (
    (
        "deck",
        {
            "uri": f"{PRICING_SITE}/decks/Pricing%20deck.pptx",
            "provider_id": "sharepoint:pricing/Pricing-deck.pptx",
            "document_version_id": "3",
            "content_hash": hashlib.sha256(b"Pricing deck.pptx, version 3").hexdigest(),
            "document_format": "pptx",
        },
    ),
    (
        "dataset_version",
        {
            "dataset": {"namespace": "postgres://warehouse.acme.example:5432", "name": "sales.public.orders"},
            "tool": "postgresql",
            "tool_ref": "sales.orders v13",
            "row_count": 1204311,
            "schema_digest": hashlib.sha256(b"sales.orders schema v13").hexdigest(),
        },
    ),
)

# ---------------------------------------------------------------------------------------------------------------------
# The report: what each step did.


@dataclass
class SeedReport:
    created: list[str] = field(default_factory=list[str])
    existing: list[str] = field(default_factory=list[str])
    refused: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    @property
    def changed(self) -> bool:
        return bool(self.created)

    def note(self, outcome: Outcome, what: str, detail: str = "") -> None:
        if outcome == "created":
            self.created.append(what)
        elif outcome == "exists":
            self.existing.append(what)
        else:
            self.refused.append((what, detail))

    def summary(self) -> str:
        lines = [
            f"created {len(self.created)}, already there {len(self.existing)}, refused {len(self.refused)}",
            "nothing changed: the demo world was already complete" if not self.changed else "",
        ]
        lines += [f"refused: {what}: {why}" for what, why in self.refused]
        return "\n".join(line for line in lines if line)


class SeedRefusedError(RuntimeError):
    """The server refused an operation the seed needs; the report names it."""


# ---------------------------------------------------------------------------------------------------------------------
# Helpers over the API.


def every(api: Api, operation: str, *, path: Mapping[str, str] | None = None, **query: Any) -> Iterator[dict[str, Any]]:
    """Every record of a paged list operation."""
    cursor: str | None = None
    while True:
        body = api.call(operation, path=path, query={**query, "cursor": cursor, "limit": 100}).expect(200).body
        if isinstance(body, list):
            yield from body  # an unpaged list
            return
        page: dict[str, Any] = body
        yield from page["items"]
        cursor = page.get("next_cursor")
        if not cursor:
            return


def idempotency(*parts: str) -> str:
    """A fixed idempotency key for one create of the seed, so a retried request replays instead of duplicating."""
    return "seed-" + hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:40]


def default_passwords_file() -> Path:
    """Where the command keeps the demo passwords: the user's state folder, never the repository."""
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "baton-demo" / "passwords.json"


class DemoPasswords:
    """The demo people's passwords: random, made on the run that creates the account, and kept by realm in a file
    only its owner may read, so the next run signs in the people of the first."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _kept(self) -> dict[str, dict[str, str]]:
        if not self.path.is_file():
            return {}
        kept: dict[str, dict[str, str]] = json.loads(self.path.read_text(encoding="utf-8"))
        return kept

    def known(self, realm: str, username: str) -> str | None:
        return self._kept().get(realm, {}).get(username)

    def new(self, realm: str, username: str) -> str:
        return self.keep(realm, username, f"Demo-{secrets.token_urlsafe(18)}")

    def keep(self, realm: str, username: str, password: str) -> str:
        kept = self._kept()
        kept.setdefault(realm, {})[username] = password
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        written = self.path.with_name(self.path.name + ".new")
        with os.fdopen(os.open(written, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
            json.dump(kept, out, indent=2, sort_keys=True)
        os.replace(written, self.path)
        return password


def refusal(answer: Answer) -> str:
    detail = answer.body.get("detail", "") if isinstance(answer.body, dict) else ""
    return f"{answer.status} {answer.problem or ''} {detail}".strip()


# ---------------------------------------------------------------------------------------------------------------------
# The world, step by step.


@dataclass
class DemoWorld:
    server_url: str
    report: SeedReport
    consoles: dict[str, Console] = field(default_factory=dict[str, Console])
    members: dict[str, str] = field(default_factory=dict[str, str])
    teams: dict[str, str] = field(default_factory=dict[str, str])
    projects: dict[str, str] = field(default_factory=dict[str, str])
    sources: dict[str, str] = field(default_factory=dict[str, str])
    milestones: dict[str, str] = field(default_factory=dict[str, str])
    agents: dict[str, str] = field(default_factory=dict[str, str])
    devices: dict[str, str] = field(default_factory=dict[str, str])
    device_tokens: dict[str, str] = field(default_factory=dict[str, str])
    items: dict[str, str] = field(default_factory=dict[str, str])
    runs: dict[str, str] = field(default_factory=dict[str, str])
    plan: str | None = None
    item_types: dict[str, str] = field(default_factory=dict[str, str])
    sessions: dict[str, str] = field(default_factory=dict[str, str])
    session_tokens: dict[str, str] = field(default_factory=dict[str, str])
    claims: dict[str, str] = field(default_factory=dict[str, str])
    claim_tokens: dict[str, int] = field(default_factory=dict[str, int])
    connector_tokens: dict[str, str] = field(default_factory=dict[str, str])

    def api(self, person: str) -> Api:
        return self.consoles[person].api


@dataclass(frozen=True)
class Target:
    """Where the seed runs: the server (and its settings, for ``bootstrap``) and the Keycloak realm it trusts."""

    settings: ServerSettings
    keycloak: Keycloak
    realm: str
    passwords: DemoPasswords
    # The password of the accounts the realm's own file created, such as the compose stack's operator realm
    # (``BATON_EMULATION_PASSWORD``): the seed signs those people in with it.
    realm_password: str | None = field(default=None, repr=False)


def seed_demo_world(target: Target, *, log: Callable[[str], None] = lambda _line: None) -> DemoWorld:
    world = DemoWorld(target.settings.public_url, SeedReport())

    def step(outcome: Outcome, what: str, detail: str = "") -> None:
        world.report.note(outcome, what, detail)
        log(f"{outcome:8} {what}{': ' + detail if detail else ''}")

    people = demo_accounts(target, step)
    _organization(target, people, world, step)
    _teams(world, step)
    _work_profiles(world, step)
    _projects(world, step)
    _item_types(world, step)
    _agents(world, step)
    _sessions(world, step)
    _labels(world, step)
    _items(world, step)
    _roles(world, step)
    _plan(world, step)
    _board(world, step)
    _take_request(world, step)
    _refunds_work(world, step)
    _document_aliases(world, step)
    _claims(world, step)
    _handoff(world, step)
    _requests(world, step)
    _commit_approval(world, step)
    _refunds_spec(world, step)
    _study(world, step)
    return world


Step = Callable[..., None]


def demo_accounts(target: Target, step: Step) -> dict[str, Person]:
    """Each person's Keycloak account in the target's realm: created once with a random password the seed keeps, or,
    when the realm already holds it, signed in with the password an earlier run kept, else the realm's own."""
    people: dict[str, Person] = {}
    for key, seed in PEOPLE.items():
        kept = target.passwords.known(target.realm, key)
        subject = target.keycloak.find_person(target.realm, key)
        if subject is not None:
            # The account of an earlier run: its password is the one that run kept.
            if kept is None and target.realm_password is not None:
                kept = target.passwords.keep(target.realm, key, target.realm_password)
            if kept is None:
                raise RuntimeError(
                    f"{seed.name} has an account in realm {target.realm}, but {target.passwords.path} keeps no "
                    "password for it: pass the realm's own with --realm-password, restore that file, or delete the "
                    "realm's demo accounts and run again"
                )
            people[key] = Person(key, seed.name, seed.email(), kept, subject=subject)
            step("exists", f"person {seed.name}")
            continue
        password = kept or target.passwords.new(target.realm, key)
        people[key] = target.keycloak.create_person(target.realm, Person(key, seed.name, seed.email(), password))
        step("created", f"person {seed.name}")
    return people


def _signed_in(server_url: str, person: Person) -> Console | None:
    try:
        return Console(server_url, person).sign_in()
    except AssertionError:
        return None


def _organization(target: Target, people: dict[str, Person], world: DemoWorld, step: Step) -> None:
    """Acme with Omar as its bootstrap admin; then every other person invited and signed in."""
    admin = _signed_in(world.server_url, people[ADMIN])
    if admin is None:
        slug, name = ORGANIZATION
        bootstrap(
            target.settings,
            slug=slug,
            name=name,
            admin_issuer=target.keycloak.issuer(target.realm),
            admin_subject=people[ADMIN].subject,
        )
        step("created", f"organization {name}")
        admin = Console(world.server_url, people[ADMIN]).sign_in()
    else:
        step("exists", f"organization {ORGANIZATION[1]}")
    world.consoles[ADMIN] = admin
    world.members[ADMIN] = _member_id(admin.api)
    organization = admin.api.call("getOrganization")
    surfaces = organization.expect(200).json().get("surfaces") or {}
    if surfaces.get("claude_connectors"):
        step("exists", "Claude connectors switched on")
    else:
        admin.api.call(
            "updateOrganization",
            body={
                "surfaces": {**surfaces, "claude_connectors": True},
                "reason": "The demo team works with Claude in claude.ai as well as on their devices.",
            },
            if_match=organization.headers.get("etag"),
        ).expect(200)
        step("created", "Claude connectors switched on")

    for key, seed in PEOPLE.items():
        if key == ADMIN:
            continue
        console = _signed_in(world.server_url, people[key])
        if console is None:
            admin.api.call(
                "createInvitation",
                body={"email": seed.email(), "org_role": seed.org_role},
                idempotency_key=idempotency("invitation", seed.email()),
            ).expect(201)
            console = Console(world.server_url, people[key]).sign_in()
            step("created", f"member {seed.name}")
        else:
            step("exists", f"member {seed.name}")
        world.consoles[key] = console
        world.members[key] = _member_id(console.api)


def _member_id(api: Api) -> str:
    return str(api.call("getMe").expect(200).json()["member"]["id"])


def _teams(world: DemoWorld, step: Step) -> None:
    admin = world.api(ADMIN)
    existing = {team["name"]: team for team in every(admin, "listTeams")}
    for key, (name, roster) in TEAMS.items():
        team = existing.get(name)
        if team is None:
            leads = [world.members[person] for person, role in roster.items() if role == "lead"]
            body: dict[str, Any] = {"name": name, **({"leads": leads} if leads else {})}
            team = admin.call("createTeam", body=body, idempotency_key=idempotency("team", name)).expect(201).json()
            step("created", f"team {name}")
        else:
            step("exists", f"team {name}")
        world.teams[key] = str(team["id"])
        detail = admin.call("getTeam", path={"teamId": world.teams[key]}).expect(200).json()
        roles = {entry["member"]["id"]: entry["role"] for entry in detail.get("members", [])}
        for person, role in roster.items():
            member = world.members[person]
            if roles.get(member) == role:
                step("exists", f"{PEOPLE[person].name} in {name} as {role}")
                continue
            admin.call(
                "addTeamMember", path={"teamId": world.teams[key], "memberId": member}, body={"role": role}
            ).expect(200)
            step("created", f"{PEOPLE[person].name} in {name} as {role}")


def _work_profiles(world: DemoWorld, step: Step) -> None:
    """Capabilities and capacity, set by each person for themselves, and Raj's away period."""
    for key, seed in PEOPLE.items():
        if not seed.capabilities and seed.capacity is None:
            continue
        api = world.api(key)
        member = api.call("getMember", path={"memberId": world.members[key]}).expect(200).json()
        wanted: dict[str, Any] = {"capabilities": list(seed.capabilities)}
        if seed.capacity is not None:
            wanted["capacity"] = seed.capacity
        if sorted(member.get("capabilities") or []) == sorted(seed.capabilities) and (
            seed.capacity is None or member.get("capacity") == seed.capacity
        ):
            step("exists", f"work profile of {seed.name}")
            continue
        answer = api.call(
            "setMemberWork",
            path={"memberId": world.members[key]},
            body={**wanted, "base_version": member["version"]},
        )
        if answer.status != 200:
            step("refused", f"setMemberWork for {seed.name}", refusal(answer))
            continue
        step("created", f"work profile of {seed.name}")

    for key, (starts, ends, note) in AWAY.items():
        api = world.api(key)
        periods = list(every(api, "listAwayPeriods", path={"memberId": world.members[key]}))
        if any(period.get("starts_on") == starts and period.get("ends_on") == ends for period in periods):
            step("exists", f"away period of {PEOPLE[key].name}")
            continue
        answer = api.call(
            "addAwayPeriod",
            path={"memberId": world.members[key]},
            body={"starts_on": starts, "ends_on": ends, "note": note},
            idempotency_key=idempotency("away", key, starts, ends),
        )
        if answer.status != 201:
            step("refused", f"addAwayPeriod for {PEOPLE[key].name}", refusal(answer))
            continue
        step("created", f"away period of {PEOPLE[key].name}")


def _projects(world: DemoWorld, step: Step) -> None:
    for seed in PROJECTS:
        api = world.api(seed.maintainer)
        found = next((one for one in every(api, "listProjects", q=seed.key) if one["key"] == seed.key), None)
        if found is None:
            body: dict[str, Any] = {"key": seed.key, "name": seed.name, "team": world.teams[seed.team]}
            if seed.tags:
                body["tags"] = list(seed.tags)
            found = api.call("createProject", body=body, idempotency_key=idempotency("project", seed.key))
            found = found.expect(201).json()
            step("created", f"project {seed.name}")
        else:
            step("exists", f"project {seed.name}")
        project = str(found["id"])
        world.projects[seed.key] = project

        bound: list[dict[str, Any]] = api.call("listBindings", path={"projectId": project}).expect(200).body
        for source in seed.sources:
            match = next((one for one in bound if _same_source(one, source)), None)
            if match is None:
                body = {"url": source.url, "kind": source.kind}
                if source.kind in {"folder", "corpus"}:
                    body["name"] = source.name
                if source.provider:
                    body["provider"] = source.provider
                answer = api.call(
                    "bindSource",
                    path={"projectId": project},
                    body=body,
                    idempotency_key=idempotency("source", seed.key, source.key),
                )
                if answer.status != 201:
                    step("refused", f"bindSource {source.name} to {seed.name}", refusal(answer))
                    continue
                match = answer.json()
                step("created", f"source {source.name} of {seed.name}")
            else:
                step("exists", f"source {source.name} of {seed.name}")
            world.sources[source.key] = str(match["source"]["id"])

        grants = {
            str((one.get("member") or {}).get("id")): one.get("role")
            for one in every(api, "listProjectGrants", path={"projectId": project})
        }
        for person, role in seed.grants:
            if grants.get(world.members[person]) == role:
                step("exists", f"{PEOPLE[person].name} {role} of {seed.name}")
                continue
            answer = api.call(
                "putProjectGrant",
                path={"projectId": project, "memberId": world.members[person]},
                body={"role": role, "reason": f"{PEOPLE[person].name} works on {seed.name} from another team."},
            )
            if answer.status != 200:
                step("refused", f"putProjectGrant {person} on {seed.name}", refusal(answer))
                continue
            step("created", f"{PEOPLE[person].name} {role} of {seed.name}")

        existing = {one["name"]: one for one in every(api, "listMilestones", path={"projectId": project})}
        for name, due in seed.milestones:
            milestone = existing.get(name)
            if milestone is None:
                milestone = (
                    api.call(
                        "createMilestone",
                        path={"projectId": project},
                        body={"name": name, "due_date": due},
                        idempotency_key=idempotency("milestone", seed.key, name),
                    )
                    .expect(201)
                    .json()
                )
                step("created", f"milestone {name} of {seed.name}")
            else:
                step("exists", f"milestone {name} of {seed.name}")
            world.milestones[name] = str(milestone["id"])


def _same_source(binding: Mapping[str, Any], seed: SourceSeed) -> bool:
    source = binding.get("source") or {}
    bare = seed.url.split("://", 1)[-1].rstrip("/").removesuffix(".git").lower()
    shown = {str(source.get("display_url", "")), str(source.get("normalized_url", "")).lower()}
    return source.get("kind") == seed.kind and bool(shown & {seed.name, seed.url, bare})


def _device_token(world: DemoWorld, name: str) -> str:
    """The device's token, enrolled only when a session must start: the same install id each run, so the device
    approved in its owner's console is the one of the earlier run."""
    if name not in world.device_tokens:
        device = DEVICE_BY_NAME[name]
        login = device_login(
            world.consoles[device.owner],
            name=device.name,
            platform=device.platform,
            install_id=idempotency("install", device.owner, device.name),
        )
        world.device_tokens[name] = login.token
        world.devices[name] = login.device_id
    return world.device_tokens[name]


def _connector_token(world: DemoWorld, agent: AgentSeed) -> str | None:
    """The connector token of a chat agent, issued in its person's console when a session must start."""
    if agent.key not in world.connector_tokens:
        answer = world.api(agent.person).call(
            "createConnectorToken",
            body={"name": agent.label, "scopes": ["read", "claims", "work", "plans", "ledger", "handoffs", "inbox"]},
        )
        if answer.status != 201:
            return None
        world.connector_tokens[agent.key] = str(answer.json()["token"])
    return world.connector_tokens[agent.key]


def _agents(world: DemoWorld, step: Step) -> None:
    """Each agent with its person: it comes to be with its first session (resolve_agent), then its person sets its
    label, capacity and capabilities in the console."""
    for agent in AGENTS:
        api = world.api(agent.person)
        found = _find_agent(world, agent)
        if found is None:
            first = next(seed for seed in SESSIONS if seed.agent == agent.key)
            answer = _start_session(world, first)
            if answer.status not in {200, 201}:
                step("refused", f"startSession {first.key} (the first session of {agent.label})", refusal(answer))
                continue
            found = _find_agent(world, agent)
            if found is None:
                step("refused", f"listAgents after the first session of {agent.key}", "the agent is not listed")
                continue
            step("created", f"agent {agent.label} of {PEOPLE[agent.person].name}")
        else:
            step("exists", f"agent {agent.label} of {PEOPLE[agent.person].name}")
        world.agents[agent.key] = str(found["id"])

        capabilities_kept = _same(found.get("capabilities"), list(agent.capabilities))
        if found.get("capacity") == agent.capacity and capabilities_kept:
            step("exists", f"work profile of {agent.label} of {PEOPLE[agent.person].name}")
            continue
        if found.get("capacity") == agent.capacity and int(found["version"]) > 1:
            # An earlier run sent the capabilities and the server answered 200 without keeping them; sending them
            # again would change the agent's version on every run.
            step("refused", f"updateAgent capabilities of {agent.key}", "answered 200 but not stored by the server")
            continue
        answer = api.call(
            "updateAgent",
            path={"agentId": world.agents[agent.key]},
            body={"capabilities": list(agent.capabilities), "capacity": agent.capacity},
            if_match=f'"{found["version"]}"',
        )
        if answer.status != 200:
            step("refused", f"updateAgent {agent.key}", refusal(answer))
            continue
        kept = _find_agent(world, agent) or {}
        step("created", f"work profile of {agent.label} of {PEOPLE[agent.person].name}")
        if not _same(kept.get("capabilities"), list(agent.capabilities)):
            step("refused", f"updateAgent capabilities of {agent.key}", "answered 200 but not stored by the server")


def _find_agent(world: DemoWorld, agent: AgentSeed) -> dict[str, Any] | None:
    mine = every(world.api(agent.person), "listAgents", member=world.members[agent.person])
    return next((one for one in mine if one.get("label") == agent.label and one["host_kind"] == agent.host_kind), None)


def _same(current: Any, wanted: Any) -> bool:
    if isinstance(wanted, list):
        return sorted(current or []) == sorted(wanted)
    return current == wanted


def heartbeat(world: DemoWorld) -> dict[str, int]:
    """Renew the lease of each agent session of the demo world with its own token, as its agent does every 30 s
    (heartbeatSession): without it a device session turns stale minutes after the seed, while the fixture world's
    agents are active. Answers each session's status, by its seed key."""
    answered: dict[str, int] = {}
    for seed in SESSIONS:
        if seed.key not in world.sessions:
            continue
        if seed.key not in world.session_tokens:
            _start_session(world, seed)
        answered[seed.key] = (
            Api(world.server_url, token=world.session_tokens[seed.key])
            .call("heartbeatSession", path={"sessionId": world.sessions[seed.key]}, body={})
            .status
        )
    return answered


def _start_session(world: DemoWorld, seed: SessionSeed) -> Answer:
    """Start one session with its place (a source and a part of it), with the agent's device or connector token."""
    agent = AGENT_BY_KEY[seed.agent]
    token = _device_token(world, agent.device) if agent.device else _connector_token(world, agent)
    if token is None:
        raise SeedRefusedError(f"createConnectorToken for {agent.key} was refused")
    place: dict[str, Any] = {"source": world.sources[seed.source]}
    if seed.part is not None:
        place["part"] = {"kind": seed.part[0], "label": seed.part[1]}
    if agent.device is None:
        answer = _start_chat(world, seed, token, place)
    else:
        body: dict[str, Any] = {
            "host_kind": agent.host_kind,
            "host_session_id": seed.key,
            "agent_label": agent.label,
            "project": world.projects[seed.project],
            "place": place,
        }
        answer = Api(world.server_url, token=token).call("startSession", body=body)
    if answer.status in {200, 201}:
        started = answer.json()
        world.sessions[seed.key] = str(started["session"]["id"])
        if started.get("session_token"):
            world.session_tokens[seed.key] = str(started["session_token"]["token"])
        else:
            world.session_tokens[seed.key] = token
    return answer


# The name a chat host gives itself over MCP (clientInfo.name), from which the server reads its host kind.
CHAT_CLIENT_NAMES = {"mcp:claude-ai": "Claude", "mcp:chatgpt": "ChatGPT"}


def _start_chat(world: DemoWorld, seed: SessionSeed, token: str, place: dict[str, Any]) -> Answer:
    """A chat opens its session as Claude or ChatGPT does, with the MCP tool baton_session on its connector token:
    the session stays on the connector. A REST startSession on a connector token is a cloud start instead (Claude
    Code on the web, contracts/hooks.md "Cloud sessions"). The tool keeps the session token to the server, so the
    chat's later calls go on its connector token. Answered as startSession would, 201 or the tool's problem."""
    agent = AGENT_BY_KEY[seed.agent]
    arguments = {
        "host_session_id": seed.key,
        "agent_label": agent.label,
        "project": world.projects[seed.project],
        "place": place,
    }

    async def opened() -> ToolAnswer:
        url = f"{world.server_url}/mcp"
        async with connect(
            url, version="2025-11-25", token=token, client_name=CHAT_CLIENT_NAMES[agent.host_kind]
        ) as mcp:
            return await mcp.call("baton_session", arguments)

    tool = asyncio.run(opened())
    body = dict(tool.structured or {})
    if tool.is_error:
        found = body.get("problem")
        problem: dict[str, Any] = found if isinstance(found, dict) else {"detail": tool.text}
        status = int(problem.get("status", 400))
        return Answer("baton_session", status, httpx.Headers(), problem, PROBLEM_MEDIA_TYPE)
    return Answer("baton_session", 201, httpx.Headers(), body, "application/json")


def _live_session(world: DemoWorld, seed: SessionSeed) -> dict[str, Any] | None:
    agent = AGENT_BY_KEY[seed.agent]
    sessions = every(
        world.api(agent.person),
        "listSessions",
        member=world.members[agent.person],
        project=world.projects[seed.project],
        live="true",
    )
    for session in sessions:
        place = session.get("place") or {}
        part = place.get("part") or None
        wanted_part = {"kind": seed.part[0], "label": seed.part[1]} if seed.part else None
        if (
            (session.get("agent") or {}).get("id") == world.agents.get(seed.agent)
            and (place.get("source") or {}).get("id") == world.sources[seed.source]
            and (part and {"kind": part.get("kind"), "label": part.get("label")}) == wanted_part
        ):
            return session
    return None


def _sessions(world: DemoWorld, step: Step) -> None:
    for seed in SESSIONS:
        if seed.agent not in world.agents:
            step("refused", f"session {seed.key}", f"its agent {seed.agent} is missing")
            continue
        found = _live_session(world, seed)
        if found is not None:
            world.sessions[seed.key] = str(found["id"])
            step("exists", f"session {seed.key}")
            continue
        answer = _start_session(world, seed)
        if answer.status not in {200, 201}:
            step("refused", f"startSession {seed.key}", refusal(answer))
            continue
        step("created", f"session {seed.key}")


def _item_types(world: DemoWorld, step: Step) -> None:
    """The four kinds of work of the console: Acme's own item types while the built-in ones are not loaded."""
    admin = world.api(ADMIN)
    existing: list[dict[str, Any]] = admin.call("listItemTypes").expect(200).body
    keys = {str(one["key"]) for one in existing}
    for key, (name, prefix, base) in ITEM_TYPES.items():
        if base in keys:
            world.item_types[key] = base
            step("exists", f"item type {base} for {name.lower()} work")
            continue
        if key in keys:
            world.item_types[key] = key
            step("exists", f"item type {name}")
            continue
        document = json.loads((CONTRACT_ITEM_TYPES / f"{base}.v1.json").read_text(encoding="utf-8"))
        template = {name_: value for name_, value in document.items() if name_ in TEMPLATE_FIELDS}
        template.update(
            {
                "ref": f"org:item-type/{key}@1",
                "kind": "item-type",
                "name": key,
                "version": 1,
                "meta": document["meta"],
                "title": name,
                "key": key,
                "prefix": prefix,
                "built_in": False,
            }
        )
        answer = admin.call(
            "createItemType",
            body={
                "key": key,
                "name": name,
                "prefix": prefix,
                "template": template,
                "reason": f"Acme tracks {name.lower()} work as its own kind of work.",
            },
            idempotency_key=idempotency("item-type", key),
        )
        if answer.status != 201:
            step("refused", f"createItemType {key}", refusal(answer))
            continue
        world.item_types[key] = key
        step("created", f"item type {name}")


def _assignee(world: DemoWorld, who: Who) -> dict[str, str]:
    if who is None:
        return {}
    if who == "team":
        return {"assignee_team": world.teams["payments"]}
    person, agent = who
    if agent is not None and agent in world.agents:
        return {"assignee_agent": world.agents[agent]}
    return {"assignee_member": world.members[person]}


def _author(seed: ItemSeed) -> str:
    """Who creates the item: its responsible person, or the plan's owner for team and unassigned work."""
    return seed.who[0] if isinstance(seed.who, tuple) else "lea"


def _labels(world: DemoWorld, step: Step) -> None:
    """The labels the items carry: an item names only labels that exist."""
    api = world.api("lea")
    existing = {str(one["name"]) for one in every(api, "listLabels")}
    for name in dict.fromkeys(label for seed in ITEMS for label in seed.labels):
        if name in existing:
            step("exists", f"label {name}")
            continue
        answer = api.call("createLabel", body={"name": name}, idempotency_key=idempotency("label", name))
        if answer.status != 201:
            step("refused", f"createLabel {name}", refusal(answer))
            continue
        step("created", f"label {name}")


def _items(world: DemoWorld, step: Step) -> None:
    project = world.projects[LAUNCH]
    found = {str(one["title"]): one for one in every(world.api("lea"), "listItems", project=project)}
    for seed in ITEMS:
        item = found.get(seed.title)
        api = world.api(_author(seed))
        if item is None:
            body: dict[str, Any] = {
                "type": world.item_types.get(seed.kind, seed.kind),
                "title": seed.title,
                "project": project,
                "state": "ready",
                "priority": seed.priority,
                "milestone": world.milestones[seed.milestone],
                "capability": CAPABILITY[seed.kind],
                "reason": "The launch plan names who approves this work.",
                **_assignee(world, seed.who),
            }
            if seed.accountable is not None:
                body["accountable"] = world.members[seed.accountable]
            if seed.due:
                body["due_date"] = seed.due
            body.update(ITEM_DETAILS[seed.kind])
            if seed.labels:
                body["labels"] = list(seed.labels)
            answer = api.call("createItem", body=body, idempotency_key=idempotency("item", seed.title))
            if answer.status != 201:
                step("refused", f"createItem {seed.title}", refusal(answer))
                continue
            item = answer.json()
            step("created", f"item {seed.title}")
        else:
            step("exists", f"item {seed.title}")
        world.items[seed.title] = str(item["id"])

    for seed in ITEMS:
        if seed.title in world.items:
            _move_to(world, seed, step)


def _move_to(world: DemoWorld, seed: ItemSeed, step: Step) -> None:
    """Walk the item from ready to its state through the moves its state machine allows."""
    api = world.api(_author(seed))
    item_id = world.items[seed.title]
    item = api.call("getItem", path={"itemId": item_id}).expect(200).json()
    path = PATH_TO[seed.state]
    reached = {"ready": 0, "backlog": 1, **{STATE_AFTER[event]: index + 1 for index, event in enumerate(path)}}
    position = reached.get(str(item["state"]))
    if seed.blocked_by and seed.state == "blocked":
        _depend(world, seed, step)  # before the state, so a rerun counts the dependency the first run added
    if item["state"] == seed.state:
        if seed.title in DONE_EVIDENCE:
            step("exists", f"{DONE_EVIDENCE[seed.title].kind} of {seed.title}")
        step("exists", f"{seed.title} is {seed.state}")
        return
    if position is None:
        step("refused", f"{seed.title} toward {seed.state}", f"it is {item['state']}, off the seed's path")
        return
    for event in path[position:]:
        if event == "done" and not _criteria_checked(api, item_id, seed, step):
            return
        if event == "done" and seed.title in DONE_EVIDENCE and not _done_evidence(world, seed, item_id, step):
            return
        body: dict[str, Any] = {"event": event}
        if event == "block":
            body["reason"] = f"Waits for {seed.blocked_by}."
        elif event == "defer":
            body["reason"] = "Not before the public launch: the pricing proposal comes first."
        answer = api.call(
            "transitionItem",
            path={"itemId": item_id},
            body=body,
            idempotency_key=idempotency("move", seed.title, event),
        )
        if answer.status != 200:
            step("refused", f"transitionItem {event} of {seed.title}", refusal(answer))
            return
    step("created", f"{seed.title} is {seed.state}")


def _criteria_checked(api: Api, item_id: str, seed: ItemSeed, step: Step) -> bool:
    """Check every done-when criterion of the template before the item is done, as its reviewer does."""
    item = api.call("getItem", path={"itemId": item_id}).expect(200).json()
    criteria = item.get("criteria") or []
    if all(criterion.get("checked") for criterion in criteria):
        return True
    answer = api.call(
        "updateItem",
        path={"itemId": item_id},
        body={
            "criteria": [{"text": criterion["text"]["text"], "checked": True} for criterion in criteria],
            "base_version": item["version"],
            "reason": "Every done-when criterion was checked in review.",
        },
        idempotency_key=idempotency("criteria", seed.title),
    )
    if answer.status != 200:
        step("refused", f"updateItem criteria of {seed.title}", refusal(answer))
        return False
    return True


def _done_evidence(world: DemoWorld, seed: ItemSeed, item_id: str, step: Step) -> bool:
    """Record what the item's template requires before done (R41.4, R49.5): the producer's result on the item, a
    passed check on it by someone independent, and the approval the template asks for."""
    evidence = DONE_EVIDENCE[seed.title]
    producer = world.api(evidence.producer)
    found = next(iter(every(producer, "listResults", item=item_id, kind=evidence.kind)), None)
    if found is None:
        if evidence.kind == "finding":
            answer = producer.call(
                "recordFinding",
                body={
                    "statement": evidence.details["statement"],
                    "confidence": "high",
                    "project": world.projects[LAUNCH],
                    "item": item_id,
                    "citations": [
                        {
                            "uri": evidence.details["uri"],
                            "retrieved_at": RETRIEVED_AT,
                            "selector": {"type": "TextQuoteSelector", "exact": evidence.details["quote"]},
                        }
                    ],
                },
                idempotency_key=idempotency("done-evidence", seed.title),
            )
        else:
            answer = producer.call(
                "recordResult",
                body={
                    "kind": evidence.kind,
                    "details": evidence.details,
                    "project": world.projects[LAUNCH],
                    "item": item_id,
                },
                idempotency_key=idempotency("done-evidence", seed.title),
            )
        if answer.status != 201:
            step("refused", f"{evidence.kind} of {seed.title}", refusal(answer))
            return False
        recorded = answer.json()
        found = recorded["result"] if evidence.kind == "finding" else recorded
        step("created", f"{evidence.kind} of {seed.title}")
    else:
        step("exists", f"{evidence.kind} of {seed.title}")
    result_id = str(found["id"])
    check_body: dict[str, Any] = {"kind": evidence.check, "outcome": "passed"}
    if evidence.check == "fact_check":
        finding = producer.call("getFinding", path={"resultId": result_id}).expect(200).json()
        check_body["evidence"] = {
            "citations": [{"citation": citation["id"], "outcome": "unchanged"} for citation in finding["citations"]]
        }
    check = world.api(evidence.checker).call(
        "recordCheck",
        path={"resultId": result_id},
        body=check_body,
        idempotency_key=idempotency("done-check", seed.title),
    )
    if check.status != 201:
        step("refused", f"recordCheck {evidence.check} of {seed.title}", refusal(check))
        return False
    if evidence.approver is None:
        return True
    approver = world.api(evidence.approver)
    version = approver.call("getResult", path={"resultId": result_id}).expect(200).json()["version"]
    approval = approver.call(
        "approveResult",
        path={"resultId": result_id},
        body={"evidence": [str(check.json()["id"])], "covers_version": version},
        idempotency_key=idempotency("done-approval", seed.title),
    )
    if approval.status != 201:
        step("refused", f"approveResult of {seed.title}", refusal(approval))
        return False
    return True


def _depend(world: DemoWorld, seed: ItemSeed, step: Step) -> None:
    assert seed.blocked_by is not None
    api = world.api(_author(seed))
    item_id = world.items[seed.title]
    blocker = world.items.get(seed.blocked_by)
    if blocker is None:
        return
    blockers = api.call("listDependencies", path={"itemId": item_id}).expect(200).body["blocked_by"]
    if any(one["blocker"] == blocker for one in blockers):
        step("exists", f"{seed.title} depends on {seed.blocked_by}")
        return
    answer = api.call(
        "addDependency",
        path={"itemId": item_id},
        body={"blocker": blocker},
        idempotency_key=idempotency("dependency", seed.title, seed.blocked_by),
    )
    if answer.status != 201:
        step("refused", f"addDependency {seed.title} on {seed.blocked_by}", refusal(answer))
        return
    step("created", f"{seed.title} depends on {seed.blocked_by}")


def _roles(world: DemoWorld, step: Step) -> None:
    """Consulted and informed on the plan's key items (ADR 0044's four roles)."""
    for title, (consulted, informed) in ROLES.items():
        item_id = world.items.get(title)
        if item_id is None:
            continue
        api = world.api("lea")
        item = api.call("getItem", path={"itemId": item_id}).expect(200).json()
        have_c = {str((one.get("member") or {}).get("id")) for one in item.get("consulted") or []}
        have_i = {str((one.get("member") or {}).get("id")) for one in item.get("informed") or []}
        add_c = [{"member": world.members[one]} for one in consulted if world.members[one] not in have_c]
        add_i = [{"member": world.members[one]} for one in informed if world.members[one] not in have_i]
        if not add_c and not add_i:
            step("exists", f"roles on {title}")
            continue
        body: dict[str, Any] = {"base_version": item["version"]}
        if add_c:
            body["consulted_add"] = add_c
        if add_i:
            body["informed_add"] = add_i
        answer = api.call(
            "assignItem", path={"itemId": item_id}, body=body, idempotency_key=idempotency("roles", title)
        )
        if answer.status != 200:
            step("refused", f"assignItem roles on {title}", refusal(answer))
            continue
        step("created", f"roles on {title}")


def _plan(world: DemoWorld, step: Step) -> None:
    api = world.api("lea")
    project = world.projects[LAUNCH]
    plan = next((one for one in every(api, "listPlans", project=project) if one["title"] == PLAN_TITLE), None)
    if plan is None:
        answer = api.call(
            "createPlan",
            body={
                "kind": "plan",
                "project": project,
                "title": PLAN_TITLE,
                "body": PLAN_BODY,
                "reason": "The launch needs one plan that says who does what.",
            },
            idempotency_key=idempotency("plan", PLAN_TITLE),
        )
        if answer.status != 201:
            step("refused", f"createPlan {PLAN_TITLE}", refusal(answer))
            return
        plan = answer.json()
        step("created", f"plan {PLAN_TITLE}")
    else:
        step("exists", f"plan {PLAN_TITLE}")
    world.plan = str(plan["id"])

    work = api.call("getPlanWork", path={"planId": world.plan}).expect(200).json()
    held = {str(unit.get("id")) for unit in work.get("units", work.get("items", []))}
    missing = [world.items[title] for title in PLAN_ITEMS if title in world.items and world.items[title] not in held]
    if missing:
        answer = api.call(
            "addPlanWork",
            path={"planId": world.plan},
            body={"items": missing, "reason": "These items are the launch's work."},
            idempotency_key=idempotency("plan-work", PLAN_TITLE, *missing),
        )
        if answer.status != 200:
            step("refused", "addPlanWork", refusal(answer))
        else:
            step("created", f"{len(missing)} items in {PLAN_TITLE}")
    else:
        step("exists", f"the items of {PLAN_TITLE}")

    plan = api.call("getPlan", path={"planId": world.plan}).expect(200).json()
    settings: dict[str, Any] = plan.get("settings") or {}
    wanted = {
        "owner": world.members["lea"],
        # Closed to take (plan-work.ts ``openToTake: false``): asking to take opens a take request for Lea.
        "open_to_take": False,
        "default_accountable": world.members["lea"],
        "milestone": world.milestones["Pricing proposal"],
    }
    current = {
        "owner": _id_of(plan.get("owner")),
        "open_to_take": settings.get("open_to_take"),
        "default_accountable": _id_of(settings.get("default_accountable")),
        "milestone": _id_of(settings.get("milestone")),
    }
    if current == wanted:
        step("exists", f"settings of {PLAN_TITLE}")
        return
    body = {**wanted, "reason": "Lea owns the launch plan and decides who takes its open work."}
    if settings.get("version"):
        body["base_version"] = settings["version"]
    answer = api.call("updatePlanSettings", path={"planId": world.plan}, body=body)
    if answer.status != 200:
        step("refused", "updatePlanSettings", refusal(answer))
        return
    step("created", f"settings of {PLAN_TITLE}")


def _id_of(value: Any) -> Any:
    return value.get("id") if isinstance(value, dict) else value


def _board(world: DemoWorld, step: Step) -> None:
    api = world.api("lea")
    project = world.projects[LAUNCH]
    board = api.call("getBoard", query={"project": project}).expect(200).json()
    limits = {str(column.get("state")): column.get("limit") for column in board.get("columns", [])}
    if all(limits.get(state) == limit for state, limit in WIP_LIMITS.items()):
        step("exists", "WIP limits of the EU fee launch board")
        return
    body: dict[str, Any] = {"columns": [{"state": state, "limit": limit} for state, limit in WIP_LIMITS.items()]}
    version = board.get("limits_version")
    if version:
        body["base_version"] = version
    answer = api.call(
        "putBoardLimits",
        query={"project": project},
        body=body,
        idempotency_key=idempotency("board-limits", project, str(version)),
    )
    if answer.status != 200:
        step("refused", "putBoardLimits", refusal(answer))
        return
    step("created", "WIP limits of the EU fee launch board")


def _take_request(world: DemoWorld, step: Step) -> None:
    """Ana asks to take Source review for FR fees: a take request for the plan's owner."""
    for seed in ITEMS:
        if not seed.take or seed.title not in world.items:
            continue
        api = world.api("ana")
        item = api.call("getItem", path={"itemId": world.items[seed.title]}).expect(200).json()
        subject = f"item:{world.items[seed.title]}"
        asked = any(
            one.get("kind") == "take" and one.get("subject") == subject and one.get("state") == "open"
            for one in every(api, "listRequests", direction="sent")
        )
        if asked or item.get("take_requests_open"):
            step("exists", f"take request on {seed.title}")
            continue
        answer = api.call(
            "takeItem",
            path={"itemId": world.items[seed.title]},
            body={
                "for": "self",
                "note": TAKE_NOTE,
                "base_version": item["version"],
            },
            idempotency_key=idempotency("take", seed.title),
        )
        if answer.status != 200:
            step("refused", f"takeItem {seed.title}", refusal(answer))
            continue
        if answer.json().get("outcome") != "requested":
            step("refused", f"takeItem {seed.title}", f"outcome {answer.json().get('outcome')}, not a take request")
            continue
        step("created", f"take request on {seed.title}")


def _document_aliases(world: DemoWorld, step: Step) -> None:
    """Lea's Claude Cowork reports the study document's provider id for its address in the study's library."""
    uri, provider_id = STUDY_DOCUMENT
    source = world.sources["study"]
    api = world.api("lea")
    if any(
        one.get("provider_id") == provider_id for one in every(api, "listDocumentAliases", path={"sourceId": source})
    ):
        step("exists", "alias of EU fee study.docx")
        return
    answer = api.call(
        "reportDocumentAlias",
        path={"sourceId": source},
        body={"uri": uri, "provider_id": provider_id},
        idempotency_key=idempotency("alias", provider_id),
    )
    if answer.status not in {200, 201}:
        step("refused", "reportDocumentAlias EU fee study.docx", refusal(answer))
        return
    step("created", "alias of EU fee study.docx")


def _claims(world: DemoWorld, step: Step) -> None:
    for seed in CLAIMS:
        session_key = seed.session
        token = world.session_tokens.get(session_key)
        session = world.sessions.get(session_key)
        if session is None:
            step("refused", f"claim {seed.key}", f"its session {session_key} is missing")
            continue
        session_seed = SESSION_BY_KEY[session_key]
        person = AGENT_BY_KEY[session_seed.agent].person
        held = list(every(world.api(person), "listClaims", project=world.projects[session_seed.project], live="true"))
        resource = _resource(world, seed)
        mine = next((one for one in held if _same_claim(one, session, resource)), None)
        if mine is None:
            # A session that ends keeps the claims a pending handoff carries (claims.md P10 and P13): Ana's drafts
            # claim waits in her handoff to Lea, held by an earlier session of the same agent, so it is the seed's.
            agent = world.agents.get(session_seed.agent)
            mine = next((one for one in held if _carried_by_a_handoff(one, agent, resource)), None)
        if mine is not None:
            world.claims[seed.key] = str(mine["id"])
            world.claim_tokens[seed.key] = int(mine.get("fencing_token") or 0)
            step("exists", f"claim {seed.key}")
            continue
        if token is None:
            # The session lives on from an earlier run, but its token was shown only then: start it again (the
            # same host session id resumes it) to hold its token.
            _start_session(world, session_seed)
            token = world.session_tokens.get(session_key)
            session = world.sessions[session_key]
        body: dict[str, Any] = {"resource": resource, "mode": seed.mode, "session": session}
        if seed.reason is not None:
            body["reason"] = seed.reason
        if seed.wait:
            body.update({"wait": True, "wait_minutes": CLAIM_WAIT_MINUTES})
        answer = Api(world.server_url, token=token).call(
            "createClaim", body=body, idempotency_key=idempotency("claim", seed.key, session)
        )
        if answer.status != 200 or answer.json().get("outcome") != ("waiting" if seed.wait else "granted"):
            outcome = answer.json().get("outcome") if answer.status == 200 else None
            step("refused", f"createClaim {seed.key}", f"outcome {outcome}" if outcome else refusal(answer))
            continue
        claim = answer.json()["claim"]
        world.claims[seed.key] = str(claim["id"])
        world.claim_tokens[seed.key] = int(claim.get("fencing_token") or 0)
        step("created", f"claim {seed.key}")


# The longest a claim may wait (createClaim's wait_minutes): Ben still waits when the console's flows run.
CLAIM_WAIT_MINUTES = 480


def _resource(world: DemoWorld, seed: ClaimSeed) -> dict[str, Any]:
    session_seed = SESSION_BY_KEY[seed.session]
    resource = dict(seed.resource)
    resource["project"] = world.projects[session_seed.project]
    if resource["kind"] in {"path", "doc", "doc_part"}:
        resource["source"] = world.sources[session_seed.source]
    return resource


def _same_claim(claim: Mapping[str, Any], session: str, resource: Mapping[str, Any]) -> bool:
    holder = (claim.get("holder") or {}).get("session") or {}
    return holder.get("id") == session and _same_resource(claim, resource)


def _carried_by_a_handoff(claim: Mapping[str, Any], agent: str | None, resource: Mapping[str, Any]) -> bool:
    """The claim a pending handoff carries, held by a session of ``agent`` that may have ended since."""
    holder = (claim.get("holder") or {}).get("agent") or {}
    return (
        bool(claim.get("carried_by"))
        and agent is not None
        and holder.get("id") == agent
        and _same_resource(claim, resource)
    )


def _same_resource(claim: Mapping[str, Any], resource: Mapping[str, Any]) -> bool:
    held = claim.get("resource") or {}
    same_part = (held.get("part") or {}).get("label") == (resource.get("part") or {}).get("label")
    # A claim without patterns (a document, a question) reads back with an empty list.
    same_place = (held.get("patterns") or None) == resource.get("patterns") and held.get("document") == resource.get(
        "document"
    )
    return (
        held.get("kind") == resource["kind"] and held.get("named") == resource.get("named") and same_part and same_place
    )


def _handoff(world: DemoWorld, step: Step) -> None:
    """Sessions hand their work to a person: each handoff carries its claims, items and runs."""
    for seed in HANDOFFS:
        what = f"handoff of {', '.join(seed.claims)} to {PEOPLE[seed.receiver].name}"
        session = world.sessions.get(seed.session)
        if session is None or any(claim not in world.claims for claim in seed.claims):
            step("refused", what, "its session or claims are missing")
            continue
        session_seed = SESSION_BY_KEY[seed.session]
        project = world.projects[session_seed.project]
        sender = AGENT_BY_KEY[session_seed.agent].person
        pending = every(world.api(sender), "listHandoffs", project=project, direction="sent")
        if any(
            (one.get("context") or {}).get("current_state", {}).get("text") == seed.current_state for one in pending
        ):
            step("exists", what)
            continue
        token = world.session_tokens.get(seed.session)
        if token is None:
            _start_session(world, session_seed)
            token = world.session_tokens[seed.session]
        body = {
            "receiver": {"kind": "member", "member": world.members[seed.receiver]},
            "project": project,
            "claims": [
                {"claim": world.claims[claim], "fencing_token": world.claim_tokens[claim]} for claim in seed.claims
            ],
            "items": [world.items[title] for title in seed.items if title in world.items],
            "runs": [world.runs[goal] for goal in seed.runs if goal in world.runs],
            "context": {"current_state": seed.current_state, "next_steps": seed.next_steps},
            "session": session,
        }
        answer = Api(world.server_url, token=token).call(
            "createHandoff", body=body, idempotency_key=idempotency("handoff", *seed.claims)
        )
        if answer.status != 201:
            step("refused", f"createHandoff of {', '.join(seed.claims)}", refusal(answer))
            continue
        step("created", what)


def _refunds_work(world: DemoWorld, step: Step) -> None:
    """Refunds API in Payments, with Ana's Claude Code on it, and the run that session works in."""
    project = world.projects[PAYMENTS]
    session_seed = SESSION_BY_KEY[REFUNDS_SESSION]
    found = next(
        (one for one in every(world.api("ana"), "listItems", project=project) if one.get("title") == REFUNDS_ITEM), None
    )
    if found is None:
        body: dict[str, Any] = {
            "type": world.item_types.get("software", "software"),
            "title": REFUNDS_ITEM,
            "project": project,
            "state": "ready",
            "milestone": world.milestones["Relay"],
            "capability": CAPABILITY["software"],
            "accountable": world.members["lea"],
            "reason": "Refunds split their handler before partial refunds ship.",
            **_assignee(world, ("ana", session_seed.agent)),
            **ITEM_DETAILS["software"],
        }
        answer = world.api("ana").call("createItem", body=body, idempotency_key=idempotency("item", REFUNDS_ITEM))
        if answer.status != 201:
            step("refused", f"createItem {REFUNDS_ITEM}", refusal(answer))
            return
        found = answer.json()
        step("created", f"item {REFUNDS_ITEM}")
    else:
        step("exists", f"item {REFUNDS_ITEM}")
    world.items[REFUNDS_ITEM] = str(found["id"])

    session = world.sessions.get(REFUNDS_SESSION)
    if session is None:
        step("refused", f"run {REFUNDS_RUN}", f"its session {REFUNDS_SESSION} is missing")
        return
    runs = every(world.api("ana"), "listRuns", project=project, session=session)
    run = next(
        (one for one in runs if (one.get("goal") or {}).get("text") == REFUNDS_RUN and one.get("ended_at") is None),
        None,
    )
    if run is None:
        if REFUNDS_SESSION not in world.session_tokens:
            _start_session(world, session_seed)
        answer = Api(world.server_url, token=world.session_tokens[REFUNDS_SESSION]).call(
            "startRun",
            body={"goal": REFUNDS_RUN, "project": project, "session": session},
            idempotency_key=idempotency("run", REFUNDS_RUN),
        )
        if answer.status not in {200, 201}:
            step("refused", f"startRun {REFUNDS_RUN}", refusal(answer))
            return
        run = answer.json()
        step("created", f"run {REFUNDS_RUN}")
    else:
        step("exists", f"run {REFUNDS_RUN}")
    world.runs[REFUNDS_RUN] = str(run["id"])


def _requests(world: DemoWorld, step: Step) -> None:
    """Inbox requests for Lea: Ben asks for the fees section, Cara for a review and for Lea's ledger export claim."""
    for seed in REQUESTS:
        what = f"{seed.kind} request from {PEOPLE[seed.sender].name}"
        api = world.api(seed.sender)
        sent = every(api, "listRequests", direction="sent")
        if any((one.get("text") or {}).get("text") == seed.text for one in sent):
            step("exists", what)
            continue
        body: dict[str, Any] = {
            "kind": seed.kind,
            "to_member": world.members["lea"],
            "project": world.projects[seed.project],
            "text": seed.text,
            "due_hours": 24,
        }
        if seed.claim is not None:
            if seed.claim not in world.claims:
                step("refused", what, f"its claim {seed.claim} is missing")
                continue
            body["subject"] = f"claim:{world.claims[seed.claim]}"
        answer = api.call("createRequest", body=body, idempotency_key=idempotency("request", seed.sender, seed.text))
        if answer.status != 201:
            step("refused", f"createRequest from {seed.sender}", refusal(answer))
            continue
        step("created", what)


def _commit_approval(world: DemoWorld, step: Step) -> None:
    """Commit 7e8f9a0 of Payments, recorded by Ben's Codex session with its two passed checks, and Ben's request that
    Lea approve it."""
    project = world.projects[PAYMENTS]
    ben = world.api("ben")
    session_seed = SESSION_BY_KEY[COMMIT_SESSION]

    def codex() -> Api:
        if COMMIT_SESSION not in world.session_tokens:
            _start_session(world, session_seed)
        return Api(world.server_url, token=world.session_tokens[COMMIT_SESSION])

    result = next(
        (
            one
            for one in every(ben, "listResults", project=project, kind="commit")
            if (one.get("details") or {}).get("sha") == COMMIT_SHA
        ),
        None,
    )
    if result is None:
        answer = codex().call(
            "recordResult",
            body={
                "kind": "commit",
                "project": project,
                "session": world.sessions[COMMIT_SESSION],
                "details": {
                    "repository": world.sources[session_seed.source],
                    "sha": COMMIT_SHA,
                    "branch": COMMIT_BRANCH,
                },
            },
            idempotency_key=idempotency("result", "commit", COMMIT_SHA),
        )
        if answer.status != 201:
            step("refused", "recordResult commit 7e8f9a0", refusal(answer))
            return
        result = answer.json()
        step("created", "commit 7e8f9a0")
    else:
        step("exists", "commit 7e8f9a0")
    checked = {str(check.get("command")) for check in result.get("checks") or []}
    for command in COMMIT_CHECKS:
        if command in checked:
            step("exists", f"check {command} of commit 7e8f9a0")
            continue
        check = codex().call(
            "recordCheck",
            path={"resultId": result["id"]},
            body={
                "kind": "tests",
                "command": command,
                "outcome": "passed",
                "output_sha256": hashlib.sha256(command.encode()).hexdigest(),
            },
            idempotency_key=idempotency("check", COMMIT_SHA, command),
        )
        if check.status != 201:
            step("refused", f"recordCheck {command}", refusal(check))
            return
        step("created", f"check {command} of commit 7e8f9a0")

    subject = f"result:{result['id']}"
    if any(one.get("subject") == subject for one in every(ben, "listRequests", direction="sent")):
        step("exists", "approval request for commit 7e8f9a0")
        return
    answer = ben.call(
        "createRequest",
        body={
            "kind": "approval",
            "to_member": world.members["lea"],
            "project": project,
            "subject": subject,
            "text": COMMIT_ASK,
            "due_hours": 24,
        },
        idempotency_key=idempotency("request", "ben", COMMIT_ASK),
    )
    if answer.status != 201:
        step("refused", "createRequest approval of commit 7e8f9a0", refusal(answer))
        return
    step("created", "approval request for commit 7e8f9a0")


def _refunds_spec(world: DemoWorld, step: Step) -> None:
    """Ana's Refunds redesign spec at version 5, a draft again after Lea approved version 3, and Ana's request that
    Lea approve version 5. Each missing version is written in order, so a run that stopped halfway goes on."""
    ana, lea = world.api("ana"), world.api("lea")
    project = world.projects[PAYMENTS]
    spec = next((one for one in every(ana, "listPlans", project=project) if one["title"] == REFUNDS_SPEC), None)
    if spec is None:
        answer = ana.call(
            "createPlan",
            body={
                "kind": "spec",
                "project": project,
                "title": REFUNDS_SPEC,
                "body": refunds_spec_body(1),
                "path_hint": REFUNDS_SPEC_PATH,
                "reason": REFUNDS_SPEC_REVISIONS[0][0],
            },
            idempotency_key=idempotency("plan", REFUNDS_SPEC),
        )
        if answer.status != 201:
            step("refused", f"createPlan {REFUNDS_SPEC}", refusal(answer))
            return
        spec = answer.json()
        step("created", f"plan {REFUNDS_SPEC}")
    else:
        step("exists", f"plan {REFUNDS_SPEC}")
    spec_id = str(spec["id"])
    version = int(spec["version"])
    for number, (reason, who) in enumerate(REFUNDS_SPEC_REVISIONS[version:], start=version + 1):
        what = f"version {number} of {REFUNDS_SPEC}"
        if who == "lea":
            answer = lea.call(
                "approvePlan",
                path={"planId": spec_id},
                body={"version": number - 1, "reason": reason},
                if_match=f'"{number - 1}"',
            )
            done = answer.status == 200
        else:
            answer = ana.call(
                "revisePlan",
                path={"planId": spec_id},
                body={"body": refunds_spec_body(number), "reason": reason, "base_version": number - 1},
            )
            done = answer.status == 201
        if not done:
            step("refused", f"{'approvePlan' if who == 'lea' else 'revisePlan'} {what}", refusal(answer))
            return
    # One record for the versions, as a rerun counts them: created when this run wrote any.
    step("exists" if version == len(REFUNDS_SPEC_REVISIONS) else "created", f"the versions of {REFUNDS_SPEC}")
    subject = f"plan:{spec_id}@{len(REFUNDS_SPEC_REVISIONS)}"
    what = f"request to approve {subject}"
    if any(one.get("subject") == subject for one in every(ana, "listRequests", direction="sent")):
        step("exists", what)
        return
    answer = ana.call(
        "createRequest",
        body={
            "kind": "approval",
            "to_member": world.members["lea"],
            "project": project,
            "text": REFUNDS_SPEC_ASK,
            "due_hours": 24,
            "subject": subject,
        },
        idempotency_key=idempotency("request", "ana", subject),
    )
    if answer.status != 201:
        step("refused", "createRequest of the spec approval", refusal(answer))
        return
    step("created", what)


def _study(world: DemoWorld, step: Step) -> None:
    """The Fee pricing study's research: corpus entries, findings with citations, and the deck and dataset results."""
    api = world.api("ana")
    corpus = world.sources.get("benchmarks")
    if corpus is not None:
        entries = {str(one.get("title")) for one in every(api, "listCorpusEntries", path={"sourceId": corpus})}
        for title, uri in CORPUS:
            if title in entries:
                step("exists", f"corpus entry {title}")
                continue
            answer = api.call(
                "addCorpusEntry",
                path={"sourceId": corpus},
                body={"title": title, "uri": uri, "retrieved_at": RETRIEVED_AT},
                idempotency_key=idempotency("corpus", title),
            )
            if answer.status != 201:
                step("refused", f"addCorpusEntry {title}", refusal(answer))
                continue
            step("created", f"corpus entry {title}")

    study = world.projects[STUDY]
    findings = {
        str(one.get("statement", {}).get("text") if isinstance(one.get("statement"), dict) else one.get("statement"))
        for one in every(api, "listFindings", project=study)
    }
    for statement, uri, quote in FINDINGS:
        if statement in findings:
            step("exists", f"finding {statement[:40]}")
            continue
        answer = api.call(
            "recordFinding",
            body={
                "statement": statement,
                "confidence": "high",
                "project": study,
                "topic": "question:eu-fees-de",
                "citations": [
                    {
                        "uri": uri,
                        "retrieved_at": RETRIEVED_AT,
                        "selector": {"type": "TextQuoteSelector", "exact": quote},
                    }
                ],
            },
            idempotency_key=idempotency("finding", statement),
        )
        if answer.status != 201:
            step("refused", f"recordFinding {statement[:40]}", refusal(answer))
            continue
        step("created", f"finding {statement[:40]}")

    results = list(every(api, "listResults", project=study))
    for kind, details in STUDY_RESULTS:
        if any(one.get("kind") == kind for one in results):
            step("exists", f"{kind} result of the study")
            continue
        answer = api.call(
            "recordResult",
            body={"kind": kind, "details": details, "project": study},
            idempotency_key=idempotency("result", kind),
        )
        if answer.status != 201:
            step("refused", f"recordResult {kind}", refusal(answer))
            continue
        step("created", f"{kind} result of the study")


# ---------------------------------------------------------------------------------------------------------------------
# The fixture: a server of its own for the demo world.


@contextmanager
def demo_server(
    postgres: PostgresEndpoint, keycloak: Keycloak, log_dir: Path, *, extra: Mapping[str, str] | None = None
) -> Iterator[Target]:
    """A server of its own, on a database and a Keycloak realm of its own, so the demo world's Acme (with the
    console's names and emails) never meets the Acme of the scenarios (``world.py``). ``extra`` adds server settings,
    such as the built console the server serves."""
    database = BatonDatabase.prepare(postgres, environment=base_environment(), log=log_dir / "demo-migrations.log")
    realm: str | None = None
    try:
        port = free_port()
        console = keycloak.import_console_realm(f"demo-{secrets.token_hex(3)}", f"http://127.0.0.1:{port}")
        realm = console.name
        settings = ServerSettings(
            database_url=database.app_url,
            port=port,
            oidc_issuer=keycloak.issuer(realm),
            oidc_client_id=console.client_id,
            oidc_client_secret=console.client_secret,
            extra=dict(extra or {}),
        )
        with BatonServer(settings, log=log_dir / "demo-server.log"):
            yield Target(settings, keycloak, realm, DemoPasswords(log_dir / "demo-passwords.json"))
    finally:
        database.drop()
        if realm is not None:
            keycloak.delete_realm(realm)


# ---------------------------------------------------------------------------------------------------------------------
# The command.


# The realm deploy/keycloak/realm-baton.json creates: it holds no people and signs only the chat connectors in, through
# baton's broker (ADR 0049 decision 13).
CONNECTORS_REALM = "baton"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# The role deploy/postgres/install.sql gives the migrations (BATON_OWNER_URL); the server connects as baton_app.
OWNER_ROLE = "baton_owner"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m e2e.harness.seed", description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--server-url", required=True, help="the baton server, e.g. http://127.0.0.1:8080")
    parser.add_argument(
        "--database-url",
        required=True,
        help="the URL the server connects with (PYFLY_DATA_RELATIONAL_URL in the compose stack, never "
        "BATON_OWNER_URL), for baton-server bootstrap",
    )
    parser.add_argument("--keycloak-url", required=True)
    parser.add_argument("--keycloak-admin", default="admin")
    parser.add_argument("--keycloak-admin-password", required=True)
    parser.add_argument(
        "--realm",
        default="demo",
        help="the Keycloak realm the server's console signs in at, which holds the demo people (default: demo; "
        "operator in the compose stack)",
    )
    parser.add_argument(
        "--realm-password",
        help="the password of the accounts the realm's own file created (the compose stack's BATON_EMULATION_PASSWORD)",
    )
    parser.add_argument(
        "--passwords-file",
        type=Path,
        default=default_passwords_file(),
        help="where the demo passwords are kept for the next run (default: the user's state folder)",
    )
    parser.add_argument("--quiet", action="store_true", help="print only the summary")
    arguments = parser.parse_args(argv)
    if arguments.realm == CONNECTORS_REALM:
        sys.stderr.write(
            f"the {CONNECTORS_REALM} realm holds no people: it signs chat connectors in through baton's broker; seed "
            "the realm the server's console signs in at (--realm=operator in the compose stack)\n"
        )
        return 2
    server = httpx.URL(arguments.server_url)
    if server.scheme != "http" or server.host not in LOCAL_HOSTS:
        sys.stderr.write(
            f"the seed seeds only a server on this machine (http://127.0.0.1:<port>), not {arguments.server_url}: "
            "it bootstraps the organization through the server's own database\n"
        )
        return 2
    if urlsplit(arguments.database_url).username == OWNER_ROLE:
        sys.stderr.write(
            f"--database-url connects as {OWNER_ROLE}, which runs the migrations and whose search path has no pyfly "
            "schema, so baton-server bootstrap cannot find the framework's tables; pass the URL the server connects "
            "with: PYFLY_DATA_RELATIONAL_URL from deploy/compose/.runtime/database.env\n"
        )
        return 2
    keycloak = Keycloak(arguments.keycloak_url, arguments.keycloak_admin, arguments.keycloak_admin_password)
    settings = ServerSettings(database_url=arguments.database_url, port=server.port or 80)

    def say(line: str) -> None:
        sys.stdout.write(line + "\n")

    try:
        target = Target(
            settings,
            keycloak,
            arguments.realm,
            DemoPasswords(arguments.passwords_file),
            realm_password=arguments.realm_password,
        )
        world = seed_demo_world(target, log=(lambda _l: None) if arguments.quiet else say)
    except FeatureMissingError as missing:
        sys.stderr.write(f"the server does not serve what the seed needs yet: {missing}\n")
        return 2
    say(world.report.summary())
    return 1 if world.report.refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
