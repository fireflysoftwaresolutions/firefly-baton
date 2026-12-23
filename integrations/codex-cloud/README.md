# baton in Codex cloud

Codex cloud tasks run in a container built from your repository. [setup.sh](setup.sh) is the environment's install
script: it installs the `baton` command and baton's git hooks, so commits a cloud task makes are checked against
live claims and recorded with their session.

## Set up the environment

In the environment's settings:

1. **Install script**: paste [setup.sh](setup.sh), or run it from the repository when it is committed there:

   ```bash
   bash integrations/codex-cloud/setup.sh
   ```

   It installs the CLI of the release tag it names from PyPI (`BATON_REF`, which you can set to another tag), then runs
   `baton hooks install --git`: once in the global git configuration with git 2.54 or later, otherwise in the
   checkout. It is safe to run again.

2. **Internet access**: add your baton's host to the additional allowed domains, such as `baton.example.org`, and
   keep `pypi.org` reachable for the install script.

3. **Variables**: set `BATON_URL` to your baton's address, such as `https://baton.example.org`, and `BATON_TOKEN`
   to your connector token from the console (**Devices and connectors**). Store the token as a network secret for
   your baton's host where the environment offers one, so the task sees a placeholder and never the token itself.

A cloud task acts with your own connector token: v1 has no cloud runner identity
([ADR 0041](../../docs/adr/0041-runner-identity-leaves-v1.md)). baton records the work with trust `cloud_reported`
and only advises; the git hooks and the [pull request check](../github-action/README.md) enforce.

## If something fails

| What the install script prints | Fix |
| --- | --- |
| `neither uv nor python3 is installed` | Add Python 3.11 or later to the environment |
| `could not install uv 0.13.7 with pip` | Allow `pypi.org`, or preinstall `uv` |
| `could not install the baton CLI from …` | Allow `pypi.org`, and check that `BATON_REF` names a release tag |
| `baton hooks install --git … failed` | Run `baton doctor` in the task's terminal: it names the cause |
| `git older than 2.54 installs hooks per repository` | Run the script from the repository's checkout |

See also: [the Codex plugin](../codex-plugin/README.md), [Claude Code cloud sessions](../claude-code-cloud/README.md).
