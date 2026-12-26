"""A member writes a session line by hand (R27.5): ``baton log "…"`` stores the line with her, her device and the
agent ``direct``, since no session wrote it."""

from baton_protocol.ids import encode
from packages.server.tests.unit.execution.world import ANA, DEVICE, ORG, PROJECT, World, device_principal


async def test_a_line_written_by_hand_names_the_member_her_device_and_the_direct_agent() -> None:
    """AC-496: A member writes a session line by hand."""
    world = World()
    line = await world.sessions.write_log_line(
        device_principal(),
        project_id=PROJECT.project_id,
        outcome="paired with Ben on the refund rounding",
        branch=None,
        commits=(),
    )
    (body,) = await world.views.log_lines(ORG, [line])
    assert body["outcome"]["text"] == "paired with Ben on the refund rounding"
    assert body["attribution"]["member"]["id"] == encode("mbr", ANA)
    assert body["attribution"]["device"]["id"] == encode("dev", DEVICE)
    assert (body["session"], body["attribution"]["agent"], body["attribution"]["trust"]) == (None, None, "device_cli")
    assert world.types()[-1:] == ["session.log_written"]
