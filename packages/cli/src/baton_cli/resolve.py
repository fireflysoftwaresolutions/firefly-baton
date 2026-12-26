"""Names people type, turned into the ids the API takes.

A project is its key (``acme/market-study``) or its ``prj_`` id, and defaults to the project bound to the current
directory. ``<who>`` (hooks.md) is ``me``, a member's email or ``mbr_`` id, an ``agt_`` id, a ``lan_`` id, or a team's
name or ``team_`` id. A milestone is its ``mst_`` id or its name in the project; a corpus its ``src_`` id or its name
in the project. A step is its ``stp_`` id: the contract addresses steps under their run, so the CLI finds the run
from ``--run``, a ``run_…/stp_…`` reference, the runs it has seen on this device, or ``listRuns``' step filter.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, cast

from baton_cli.context import NOT_FOUND, CommandError, Context
from baton_cli.hook.files import read_json, write_json
from baton_sdk import BatonClient, BatonProblemError
from baton_sdk.models import AssigneeWrite

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STEPS_FILE = "steps.json"
_STEP_MEMORY = 500


def project_id(client: BatonClient, context: Context, given: str | None) -> str:
    """The project named by ``--project``, else the one bound to the current directory."""
    found = optional_project(client, context, given)
    if found is None:
        raise CommandError("name the project: --project <key>, or run this inside a folder bound to one")
    return found


def optional_project(client: BatonClient, context: Context, given: str | None) -> str | None:
    if given:
        if given.startswith("prj_"):
            return given
        project = client.resolve_project(key=given).get("project")
        if project is None:
            raise CommandError(f"no project {given} that you can see", NOT_FOUND)
        return project["id"]
    repository = context.repository()
    if repository is None or repository.remote is None:
        return None
    project = client.resolve_project(remote=repository.remote).get("project")
    return project["id"] if project else None


def initiative_id(client: BatonClient, given: str | None) -> str | None:
    """An initiative's ``ini_`` id, or its slug."""
    if given is None or given.startswith("ini_"):
        return given
    for initiative in client.iterate(client.list_initiatives):
        if initiative["slug"] == given:
            return cast(str, initiative["id"])
    raise CommandError(f"no initiative {given}", NOT_FOUND)


def me(client: BatonClient) -> str:
    member = client.get_me()["member"]
    if member is None:
        raise CommandError("this token acts for no member (a service account): name a member instead of me")
    return member["id"]


def member_id(client: BatonClient, given: str) -> str:
    """``me``, an ``mbr_`` id, or a member's whole email (``findMemberByEmail``, only from the person's own device
    or console), with any spaces around it as the person typed it."""
    given = given.strip()
    if given == "me":
        return me(client)
    if given.startswith("mbr_"):
        return given
    if _EMAIL.match(given):
        try:
            found = client.find_member_by_email({"email": given})["items"]
        except BatonProblemError as problem:
            if problem.status != 403:
                raise
            raise CommandError(
                f"{given}: baton finds members by email only for you, from your own terminal or the console; inside "
                "an agent session, name the member by mbr_ id"
            ) from problem
        if found:
            return found[0]["id"]
        raise CommandError(f"no member with the email {given}", NOT_FOUND)
    raise CommandError(f"{given}: name a member by email, by mbr_ id, or as me")


def team_id(client: BatonClient, given: str) -> str:
    """A ``team_`` id, or a team's name (compared without case)."""
    if given.startswith("team_"):
        return given
    return team(client, given)[0]


def team(client: BatonClient, given: str) -> tuple[str, str]:
    """A team's ``team_`` id and name, from either (a name compared without case), for a command that prints it."""
    wanted = given.casefold()
    for found in client.iterate(client.list_teams):
        if found["id"] == given or str(found["name"]).casefold() == wanted:
            return cast(str, found["id"]), cast(str, found["name"])
    raise CommandError(f"no team named {given}", NOT_FOUND)


def assignee(client: BatonClient, given: str) -> AssigneeWrite:
    """``<who>``: exactly one holder (``AssigneeWrite``)."""
    if given.startswith("agt_"):
        return {"agent": given}
    if given.startswith("lan_"):
        return {"lane": given}
    if given.startswith("team_"):
        return {"team": given}
    if given == "me" or given.startswith("mbr_") or _EMAIL.match(given):
        return {"member": member_id(client, given)}
    return {"team": team_id(client, given)}


def holder_filter(client: BatonClient, given: str | None) -> str | None:
    """A ``holder``/``responsible`` filter value: ``me``, ``unassigned`` and ids pass as they are."""
    if given is None or given in ("me", "unassigned") or re.match(r"^(mbr|agt|team|lan)_", given):
        return given
    holder = assignee(client, given)
    return next(iter(cast(Mapping[str, str], holder).values()))


def milestone_id(client: BatonClient, project: str, given: str) -> str:
    if given.startswith("mst_"):
        return given
    wanted = given.casefold()
    for milestone in client.iterate(client.list_milestones, project_id=project):
        if str(milestone["name"]).casefold() == wanted:
            return cast(str, milestone["id"])
    raise CommandError(f"no milestone named {given} in this project", NOT_FOUND)


def corpus_source(client: BatonClient, context: Context, given: str, project: str | None) -> str:
    """A corpus's ``src_`` id, or its name among the project's bindings (``urn:baton:corpus:<name>``)."""
    if given.startswith("src_"):
        return given
    target = project_id(client, context, project)
    address = f"urn:baton:corpus:{given}"
    for binding in client.list_bindings(target):
        source = binding["source"]
        if source["kind"] == "corpus" and address in (source["normalized_url"], source["display_url"]):
            return source["id"]
    raise CommandError(f"no corpus named {given} in this project: baton source ls shows its sources", NOT_FOUND)


# Steps and their runs ---------------------------------------------------------------------------------------


def remember_runs(context: Context, runs: Iterable[Mapping[str, Any]]) -> None:
    """Note which run each step belongs to, so a later ``baton step … <stp_ id>`` finds it at once."""
    path = context.data / STEPS_FILE
    stored: dict[str, Any] = read_json(path) or {}
    changed = False
    for run in runs:
        steps: list[Any] = run.get("steps") or []
        for step in steps:
            if stored.get(step["id"]) != run["id"]:
                stored[step["id"]] = run["id"]
                changed = True
    if changed:
        write_json(path, dict(list(stored.items())[-_STEP_MEMORY:]))


def step_run(client: BatonClient, context: Context, given: str, run: str | None) -> tuple[str, str]:
    """``(run id, step id)`` for ``given`` (``stp_…`` or ``run_…/stp_…``)."""
    if "/" in given:
        run, given = given.split("/", 1)
    if not given.startswith("stp_"):
        raise CommandError(f"{given}: name a step by its stp_ id")
    if run:
        return run, given
    stored = (read_json(context.data / STEPS_FILE) or {}).get(given)
    if isinstance(stored, str):
        return stored, given
    runs = list(client.list_runs(step=given).get("items", []))  # the one run that holds it, when visible (D191)
    remember_runs(context, runs)
    for candidate in runs:
        steps: list[Any] = candidate.get("steps") or []
        if any(step["id"] == given for step in steps):
            return candidate["id"], given
    raise CommandError(f"no run you can see holds {given}: pass --run <run_ id>", NOT_FOUND)


def unit(given: str) -> tuple[str, str]:
    """``("step", id)`` for a ``stp_`` reference, else ``("item", id)``."""
    return ("step", given) if given.startswith("stp_") or "/stp_" in given else ("item", given)
