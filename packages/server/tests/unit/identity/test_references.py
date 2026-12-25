"""A person and their agent, everywhere (R46.5, R46.6): every AgentRef names the agent's person or its integrating
system and the device or connector it runs on (R46.9), and every Attribution names the surface of the write."""

import datetime as dt
import uuid

from baton_protocol.ids import encode
from baton_server.identity.application.references import References
from baton_server.identity.domain.accounts import ServiceAccount
from baton_server.identity.domain.devices import Agent, Device, DeviceKind
from baton_server.identity.domain.organization import Member, MemberKind, MemberStatus
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.principal import OrgRole

ORG = uuid.UUID("01930000-0000-7000-8000-000000000001")
ANA = uuid.UUID("01930000-0000-7000-8000-0000000000a1")
ANA_AGENT = uuid.UUID("01930000-0000-7000-8000-0000000000a2")
FORGE = uuid.UUID("01930000-0000-7000-8000-0000000000f1")
FORGE_AGENT = uuid.UUID("01930000-0000-7000-8000-0000000000f2")
ANAS_CONNECTOR = uuid.UUID("01930000-0000-7000-8000-0000000000c1")
NOW = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)

ana = Member(
    org_id=ORG,
    id=ANA,
    kind=MemberKind.PERSON,
    status=MemberStatus.ACTIVE,
    org_role=OrgRole.MEMBER,
    display_name="Ana Ruiz",
    created_at=NOW,
)
cowork = Agent(
    org_id=ORG,
    id=ANA_AGENT,
    host_kind="mcp:claude-ai",
    label="Cowork",
    created_at=NOW,
    member_id=ANA,
    device_id=ANAS_CONNECTOR,
)
connector = Device(ORG, ANAS_CONNECTOR, DeviceKind.CONNECTOR, "Claude", NOW, member_id=ANA, platform="connector")
forge = ServiceAccount(org_id=ORG, id=FORGE, name="forge", active=True, created_by=ANA, created_at=NOW)
forge_agent = Agent(
    org_id=ORG, id=FORGE_AGENT, host_kind="direct", label="forge", created_at=NOW, service_account_id=FORGE
)
references = References(
    members={ANA: ana},
    agents={ANA_AGENT: cowork, FORGE_AGENT: forge_agent},
    devices={ANAS_CONNECTOR: connector},
    service_accounts={FORGE: forge},
)


def test_an_agent_names_its_person() -> None:
    assert references.agent(ANA_AGENT) == {
        "id": encode("agt", ANA_AGENT),
        "host_kind": "mcp:claude-ai",
        "label": "Cowork",
        "member": {"id": encode("mbr", ANA), "display_name": "Ana Ruiz", "former": False},
        "service_account": None,
        "device": {"id": encode("dev", ANAS_CONNECTOR), "name": "Claude", "kind": "connector", "platform": "connector"},
    }


def test_an_integrating_systems_agent_names_the_system_and_no_device() -> None:
    body = references.agent(FORGE_AGENT)
    assert body is not None
    assert body["member"] is None
    assert body["service_account"] == {"id": encode("sva", FORGE), "name": "forge"}
    assert body["device"] is None


def test_an_agent_whose_person_is_not_loaded_reads_as_a_former_member() -> None:
    body = References(agents={ANA_AGENT: cowork}).agent(ANA_AGENT)
    assert body is not None
    assert body["member"] == {"id": encode("mbr", ANA), "display_name": "former member", "former": True}


def test_a_write_in_a_session_names_the_sessions_surface() -> None:
    attribution = Attribution(org_id=ORG, trust=TrustLevel.MCP_CONNECTOR, member_id=ANA, agent_id=ANA_AGENT)
    session = {"id": "ses_x", "host_kind": "mcp:claude-ai", "started_at": "t", "surface": "claude.ai or Claude Desktop"}
    body = references.attribution_body(attribution, at=NOW, session=session)
    assert body["surface"] == "claude.ai or Claude Desktop"
    assert body["agent"]["member"]["display_name"] == "Ana Ruiz"


def test_a_sessionless_write_names_the_console_or_the_cli() -> None:
    console = Attribution(org_id=ORG, trust=TrustLevel.CONSOLE, member_id=ANA, device_label=DeviceLabel.WEB_CONSOLE)
    cli = Attribution(org_id=ORG, trust=TrustLevel.DEVICE_CLI, member_id=ANA)
    system = Attribution.system(ORG)
    assert references.attribution_body(console, at=NOW)["surface"] == "console"
    assert references.attribution_body(cli, at=NOW)["surface"] == "cli"
    assert references.attribution_body(system, at=NOW)["surface"] is None


def test_a_sessionless_write_from_a_chat_connector_names_the_chats_surface() -> None:
    """AC-359: a plan a person saves from claude.ai, through a tool that takes no session, names the chat's surface
    beside the person and the chat's agent (R26.12, R46.5)."""
    from_chat = Attribution(org_id=ORG, trust=TrustLevel.MCP_CONNECTOR, member_id=ANA, agent_id=ANA_AGENT)
    unknown_agent = Attribution(org_id=ORG, trust=TrustLevel.MCP_CONNECTOR, member_id=ANA)
    assert references.attribution_body(from_chat, at=NOW)["surface"] == "claude.ai"
    assert references.attribution_body(unknown_agent, at=NOW)["surface"] is None


PLACEHOLDER = uuid.UUID("01930000-0000-7000-8000-0000000000b1")
merged_placeholder = Member(
    org_id=ORG,
    id=PLACEHOLDER,
    kind=MemberKind.PLACEHOLDER,
    status=MemberStatus.ACTIVE,
    org_role=OrgRole.MEMBER,
    display_name="Unmapped person 1",
    created_at=NOW,
    placeholder_identity="ana@old-mac",
    merged_into_member_id=ANA,
)


def test_a_placeholder_merged_into_a_member_names_that_member_and_so_does_a_write_it_made() -> None:
    """AC-198: after the merge every record the placeholder named names the member it merged into (R16.12, R32.3);
    identity merges only an unmerged placeholder into a person, so one step is the whole chain."""
    merged = References(members={PLACEHOLDER: merged_placeholder, ANA: ana})
    imported = Attribution(org_id=ORG, trust=TrustLevel.IMPORTED, member_id=PLACEHOLDER)
    assert merged.member(PLACEHOLDER) == {"id": encode("mbr", ANA), "display_name": "Ana Ruiz", "former": False}
    assert merged.attribution_body(imported, at=NOW)["member"] == merged.member(ANA)


def test_a_merged_placeholder_whose_member_is_not_loaded_reads_as_itself_former() -> None:
    alone = References(members={PLACEHOLDER: merged_placeholder})
    assert alone.member(PLACEHOLDER) == {
        "id": encode("mbr", PLACEHOLDER),
        "display_name": "Unmapped person 1",
        "former": True,
    }
