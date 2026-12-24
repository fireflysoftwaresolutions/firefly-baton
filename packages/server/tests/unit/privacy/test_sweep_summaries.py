"""The erasure sweep's rewrite of an erased person's name in inbox summaries (``spellings``, ``replaced`` and
``reworded``): each way a template wrote her name, whole or cut to fit its slot, becomes her pseudonym, and a name of
hers that stands inside another member's longer name stays."""

from __future__ import annotations

import pytest

from baton_server.privacy.adapters.persistence.sweep import replaced, reworded, spellings
from baton_server.shared.kernel.text import sanitize_inline

MARIA = "Maria Fernanda Gonzalez de la Vega Rodriguez y Alvarez-Montenegro"
GONE = "former member 7"


@pytest.mark.parametrize("limit", [80, 60, 40, 20], ids=["whole", "cut to 60", "cut to 40", "cut to 20"])
def test_her_name_as_a_template_cut_it_becomes_the_pseudonym(limit: int) -> None:
    summary = f"baton: {sanitize_inline(MARIA, limit)} saved src/a.py inside your claim (seen by baton watch)"

    assert replaced(summary, spellings([MARIA]), GONE) == (
        f"baton: {GONE} saved src/a.py inside your claim (seen by baton watch)"
    )


@pytest.mark.parametrize(
    ("summary", "after"),
    [
        ("Ana Ruiz broke your claim on src/**", "Ana Ruiz broke your claim on src/**"),
        ("DOC-3 is no longer yours, changed by Ana Ruiz", "DOC-3 is no longer yours, changed by Ana Ruiz"),
        ("Ana took DOC-3 from Ana Ruiz", f"{GONE} took DOC-3 from Ana Ruiz"),
        ("Lucia Ana broke your claim on src/**", "Lucia Ana broke your claim on src/**"),
    ],
    ids=["his name starts with hers", "his name ends the summary", "her name and his", "another name ends with hers"],
)
def test_her_one_word_name_inside_another_members_longer_name_stays(summary: str, after: str) -> None:
    """Ana is erased while Ana Ruiz and Lucia Ana are other members: "Ana" is a whole word of their names too."""
    assert reworded(summary, ["Ana"], GONE, ["Ana Ruiz", "Lucia Ana", "Ben Okafor"]) == after


def test_a_name_of_hers_another_member_has_whole_becomes_the_pseudonym() -> None:
    """Ana was Ana Ruiz before she renamed herself, and another member is Ana Ruiz now: a summary that words "Ana Ruiz"
    cannot say which of them it meant, and the erasure leaves no trace of hers."""
    summary = "Ana Ruiz broke your claim on src/**"

    assert reworded(summary, ["Ana", "Ana Ruiz"], GONE, ["Ana Ruiz"]) == f"{GONE} broke your claim on src/**"
