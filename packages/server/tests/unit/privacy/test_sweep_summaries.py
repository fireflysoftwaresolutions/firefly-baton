"""The erasure sweep's rewrite of an erased person's name in inbox summaries (``spellings`` and ``replaced``): each
way a template wrote her name, whole or cut to fit its slot, becomes her pseudonym."""

from __future__ import annotations

import pytest

from baton_server.privacy.adapters.persistence.sweep import replaced, spellings
from baton_server.shared.kernel.text import sanitize_inline

MARIA = "Maria Fernanda Gonzalez de la Vega Rodriguez y Alvarez-Montenegro"
GONE = "former member 7"


@pytest.mark.parametrize("limit", [80, 60, 40, 20], ids=["whole", "cut to 60", "cut to 40", "cut to 20"])
def test_her_name_as_a_template_cut_it_becomes_the_pseudonym(limit: int) -> None:
    summary = f"baton: {sanitize_inline(MARIA, limit)} saved src/a.py inside your claim (seen by baton watch)"

    assert replaced(summary, spellings([MARIA]), GONE) == (
        f"baton: {GONE} saved src/a.py inside your claim (seen by baton watch)"
    )
