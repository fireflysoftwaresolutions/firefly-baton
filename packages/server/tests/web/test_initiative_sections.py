"""``updateInitiativeSection`` over HTTP (D130, D131): an initiative's decisions and gotchas, links and sections of
kind other, each written against its version with If-Match by a contributor of a member project, answered and read
back in ``getInitiative`` as the contract's ``NoteSection``."""

from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_portfolio import Web, register, web  # noqa: F401 - the portfolio slice's fixture


def initiative(web: Web) -> str:  # noqa: F811 - the portfolio slice's fixture
    payments = answer(register(web), "createProject", 201)
    sent = {"slug": "checkout", "name": "Checkout", "projects": [payments["id"]]}
    created = answer(web.client.post("/v1/initiatives", headers=bearer("ana"), json=sent), "createInitiative", 201)
    return f"/v1/initiatives/{created['id']}"


def test_a_section_is_written_against_its_version_and_read_with_the_initiative(web: Web) -> None:  # noqa: F811
    path = initiative(web)
    sent = {"text": "Cards first.", "reason": "the kickoff"}
    written = web.client.put(f"{path}/sections/decisions_gotchas", headers=bearer("ben"), json=sent)
    section = answer(written, "updateInitiativeSection", 200)
    assert (section["section"], section["version"], section["text"]["author"]["display_name"]) == (
        "decisions_gotchas",
        1,
        "Ben",
    )
    assert (written.headers["etag"], section["updated_by"]["member"]["display_name"]) == ('"1"', "Ben")
    stale = web.client.put(
        f"{path}/sections/decisions_gotchas", headers=bearer("ana", **{"If-Match": '"5"'}), json=sent
    )
    assert answer(stale, "updateInitiativeSection", 412)["slug"] == "stale-version"
    other = web.client.put(
        f"{path}/sections/other-workstreams",
        headers=bearer("ana"),
        json={"text": "Payments and web.", "title": "Workstreams", "reason": "the kickoff"},
    )
    assert answer(other, "updateInitiativeSection", 200)["title"] == "Workstreams"
    read = answer(web.client.get(path, headers=bearer("carl")), "getInitiative", 200)
    assert [(s["section"], s.get("title"), s["text"]["text"]) for s in read["sections"]] == [
        ("decisions_gotchas", None, "Cards first."),
        ("other-workstreams", "Workstreams", "Payments and web."),
    ]


def test_a_section_the_initiative_cannot_hold_or_a_viewer_is_refused(web: Web) -> None:  # noqa: F811
    path = initiative(web)
    sent = {"text": "Designing.", "reason": "the kickoff"}
    own_field = web.client.put(f"{path}/sections/current_state", headers=bearer("ben"), json=sent)
    assert answer(own_field, "updateInitiativeSection", 422)["errors"][0]["pointer"] == "/section"
    untitled = web.client.put(f"{path}/sections/other-risks", headers=bearer("ben"), json=sent)
    assert answer(untitled, "updateInitiativeSection", 422)["errors"][0]["pointer"] == "/title"
    viewer = web.client.put(f"{path}/sections/links", headers=bearer("carl"), json=sent)
    assert answer(viewer, "updateInitiativeSection", 403)["slug"] == "forbidden"
    read = answer(web.client.get(path, headers=bearer("ben")), "getInitiative", 200)
    assert read["sections"] == []
