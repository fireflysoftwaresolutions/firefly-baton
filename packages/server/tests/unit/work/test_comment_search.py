"""Search over comments (R25.7): a comment is found by the words in it, by readers who may see its item's project."""

from __future__ import annotations

from packages.server.tests.unit.work.test_work_services import ANA, BEN, CARL, Harness, principal


async def test_a_comment_is_found_by_a_reader_of_its_project_and_by_nobody_else() -> None:
    """AC-149 (in part: the link to T-1): Ben commented "rounding differs for JPY" on T-1 in Payments, a project Cara
    cannot see. Ana's search for "JPY" finds the comment of T-1; Cara's finds nothing."""
    harness = Harness()
    await harness.setup(visibility="team")
    item = await harness.new("Refunds per currency")
    await harness.service.add_comment(principal(BEN), item, "rounding differs for JPY")

    anas = await harness.service.search(principal(ANA), "JPY", kinds=None, project_id=None, limit=None, cursor=None)
    caras = await harness.service.search(principal(CARL), "JPY", kinds=None, project_id=None, limit=None, cursor=None)

    assert [(hit.kind.value, hit.title, hit.snippet) for hit in anas.items] == [
        ("comment", f"Comment on {item}", "rounding differs for JPY")
    ]
    assert caras.items == []
