"""``baton-server``: serve the API (the default), or ``bootstrap`` the deployment's organization.

``baton-server`` (or ``baton-server serve``) starts Uvicorn through pyfly's ``launch`` with the ``pyfly.server.*``
properties of the active profile, serving ``baton_server.main:app``. ``baton-server bootstrap --slug acme --name
Acme --admin-issuer <issuer> --admin-subject <subject>`` creates the organization, its default team and the
single-use admin binding that the subject's first console sign-in redeems; it refuses when an organization exists,
unless ``--allow-additional`` says this deployment holds more than one (C-BE-09).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from typing import Any

from pyfly.config.properties.server import ServerProperties
from pyfly.core import Config, PyFlyApplication

from baton_server.app import BatonApplication, configuration_path, create_application

APP = "baton_server.main:app"


def __getattr__(name: str) -> Any:
    """``baton_server.main:app`` is built when the server imports it, not when ``bootstrap`` runs."""
    if name == "app":
        application = create_application()
        globals()["app"] = application
        return application
    raise AttributeError(name)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="baton-server", description="The firefly baton server.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", help="serve the API (the default)")
    bootstrap = commands.add_parser("bootstrap", help="create the deployment's organization and its admin binding")
    bootstrap.add_argument("--slug", required=True, help="the organization's slug, as in the console's address")
    bootstrap.add_argument("--name", required=True, help="the organization's display name")
    bootstrap.add_argument("--admin-issuer", required=True, help="the OIDC issuer of the first admin")
    bootstrap.add_argument("--admin-subject", required=True, help="the OIDC subject of the first admin")
    bootstrap.add_argument(
        "--allow-additional", action="store_true", help="create it although an organization exists already"
    )
    return parser


def serve() -> int:
    from pyfly.server import launch

    config = Config.from_file(configuration_path(), active_profiles=_active_profiles())
    launch(APP, config.bind(ServerProperties))
    return 0


def _active_profiles() -> list[str]:
    import os

    chosen = os.environ.get("PYFLY_PROFILES_ACTIVE", "").strip()
    return [profile.strip() for profile in chosen.split(",") if profile.strip()] or ["prod"]


async def bootstrap(arguments: argparse.Namespace) -> int:
    from baton_server.identity.application.api import BootstrapOrganization, OrganizationBootstrapped

    pyfly = PyFlyApplication(BatonApplication, config_path=configuration_path())
    await pyfly.startup()
    try:
        from pyfly.cqrs import CommandBus

        done = await pyfly.context.get_bean(CommandBus).send(
            BootstrapOrganization(
                slug=arguments.slug,
                name=arguments.name,
                admin_issuer=arguments.admin_issuer,
                admin_subject=arguments.admin_subject,
                allow_additional=arguments.allow_additional,
            )
        )
    finally:
        await pyfly.shutdown()
    assert isinstance(done, OrganizationBootstrapped)  # noqa: S101 - the handler's declared result
    sys.stdout.write(
        f"organization {done.slug} created (id {done.organization_id}); "
        f"sign in to the console as {arguments.admin_subject} at {done.admin_issuer} to become its admin\n"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command == "bootstrap":
        return asyncio.run(bootstrap(arguments))
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
