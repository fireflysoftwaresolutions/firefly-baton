"""Which source a path belongs to, from the CLI (R14.7): the source the git remote resolves to, or the one
``--source`` names by its address or a folder's name, when a project has several."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from baton_cli_testing.cli import SESSION, git_folder, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

STUDY = "prj_01jfb0q4z6x8n2m4k6h8g0f2d4"
WEB = "src_01jfb0q4z6x8n2m4k6h8g0f2d5"
PRICING = "src_01jfb0q4z6x8n2m4k6h8g0f2d6"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d7"


def source(source_id: str, kind: str, normalized: str, shown: str) -> dict[str, Any]:
    return {"id": source_id, "kind": kind, "normalized_url": normalized, "display_url": shown}


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of acme/web, which the study's project binds as its git source."""
    root = git_folder(tmp_path / "web", remote="git@github.com:acme/web.git")
    (root / "src" / "pricing").mkdir(parents=True)
    return root


def test_a_claim_is_on_the_remotes_git_source_and_who_asks_about_the_folder_source_it_names(
    sandbox: dict[str, str], api: ApiServer, clone: Path
) -> None:
    """AC-369: acme/market-study-eu has the git source github.com/acme/web and the folder source "Pricing". Raj's
    `baton claim src/pricing/page.tsx` in his clone is on the git source his remote resolves to; Ana's `baton who
    studies/eu.docx --source Pricing` asks about the folder source "Pricing", found by its name."""
    web = source(WEB, "git", "github.com/acme/web", "github.com/acme/web")
    pricing = source(PRICING, "folder", "urn:baton:folder:pricing", "Pricing")
    project = {"id": STUDY, "key": "acme/market-study-eu"}
    api.answer("resolveProject", {"project": project, "coordinated": True, "source": web})
    api.answer("startSession", {"session": {"id": SESSION}})
    api.answer(
        "createClaim",
        {
            "outcome": "granted",
            "claim": {"id": CLAIM, "mode": "exclusive", "resource_key": "path:src/pricing/page.tsx"},
        },
    )
    api.answer(
        "listBindings",
        [{"id": f"bnd_{WEB[4:]}", "source": web, "path_prefix": ""}, {"id": f"bnd_{PRICING[4:]}", "source": pricing}],
    )
    api.answer("checkPaths", {"results": [{"path": "studies/eu.docx", "status": "ok"}], "decision": "allow"})
    raj = signed_in(sandbox, api.origin, clone)
    ana = signed_in(sandbox, api.origin, clone)

    claimed = raj("claim", "src/pricing/page.tsx")
    asked = ana("who", "studies/eu.docx", "--source", "Pricing")

    assert (claimed[0], asked[0]) == (0, 0), (claimed, asked)
    assert ["remote=github.com" in call.path for call in api.calls("resolveProject")] == [True, True]
    (claim,) = api.calls("createClaim")
    assert (claim.body["resource"]["project"], claim.body["resource"]["source"]) == (STUDY, WEB)
    assert claim.body["resource"]["patterns"] == ["src/pricing/page.tsx"]
    (check,) = api.calls("checkPaths")
    assert (check.body["source"], check.body["paths"]) == (PRICING, ["studies/eu.docx"])
    assert api.violations == []
