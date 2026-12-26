# Exit codes

This page lists the exit codes of the `baton` command, for when you call it from a script or a CI job and need to
tell a conflict from a failure.

| Code | Meaning | Examples |
| --- | --- | --- |
| `0` | Done | A claim granted; a chain verified; the state agrees with the journal |
| `2` | Refused or invalid | A missing or wrong option; a change baton refused; a person confirmation declined or not answered within 5 minutes |
| `3` | Conflict | `baton who` or `baton check` finds a path someone else holds; a claim is refused; `baton journal verify` does not verify; `baton verify state` disagrees |
| `4` | Not found | The item, plan, handoff, or project does not exist, or you cannot see it |
| `5` | baton is unreachable or failed on its side, and the command failed open | Run it again; what a hook recorded waits in the outage buffer |
| `6` | Denied because baton is unreachable or failed, and the project fails closed | Wait for baton, or ask the contact the message names |
| `130` | Stopped with Ctrl-C | — |

Every command takes `--json` to print the API's fields, so a script reads the facts from the output and the outcome
from the exit code. From a clone of a repository that is a project's source:

```bash
baton who docs/refunds.md --json
echo $?
```

The answer's `decision` is `allow` and the code `0` while nobody else holds the path; outside a git repository the
command answers `run this inside a git repository` with code `2`.

The hooks of Claude Code, Codex, and git answer their host in the host's own format; see
[the hooks contract](../../contracts/hooks.md#rendering-answers-per-host).

## See also

[Command reference](../cli.md) · [Problem types](problem-types.md) · [Resilience](../concepts/resilience.md)
