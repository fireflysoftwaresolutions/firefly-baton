# Resilience: when baton cannot be reached

This page explains what happens to people and agents when baton is unreachable or fails, how their work comes back
into baton afterward, and what the deployment promises about lost data and downtime.

## Agents keep working: fail open

baton guides the work; it never holds it hostage. When a hook cannot reach baton within its budget (1.5 seconds for
an edit), the project's claim rule **When baton cannot be reached** decides:

| Rule | What the agent sees | What happens to edits |
| --- | --- | --- |
| `open` (the default) | `baton unreachable: working uncoordinated`, on the first affected action and then at most every 10 minutes | Allowed, and recorded in the device's outage buffer |
| `closed` | `baton is unreachable and … requires a claim; edits are paused. Ask an admin: …`, with the contact the project names | Edits and commits of paths that need claims are denied; reads and exempt paths are allowed; everything is buffered |

A device that never reached baton has no cached rule, so it fails open. After a failure, the `baton` command skips
the network for 30 seconds, answering from the buffer in under 50 milliseconds, then probes baton once.

Chat apps have no buffer: a tool call to an unreachable baton fails, and the agent says so.

## The outage buffer and the replay

Each device buffers what happened while baton was away: paths, hashes, tool names, and outcomes, never tokens or
tool input. The buffer keeps up to 7 days, 10,000 events, or 20 MB, whichever comes first; past that, events are
counted and the replay records the gap.

When baton answers again, the `baton` command sends the buffer in order (`baton replay` does it by hand). baton
records each event once, marks it as replayed, never grants or extends a claim for it, and tells the holder of any
part that someone edited while it was claimed. It compares each edit with the claims granted since the outage
began, at most the buffer's 7 days before the replay arrives, and remembers when a session's outage began, so a long
buffer sent over several calls finds every crossing. A work item change based on an old version goes to the
person's inbox as not applied. See [Recover after an outage](../how-to/recover-after-an-outage.md).

## The server stays honest under failure

- **No answer from a cache.** A replica that cannot reach PostgreSQL refuses every change with `503 unavailable`
  instead of guessing; claims are never decided from a cache.
- **Readiness.** A replica stops taking requests while PostgreSQL does not answer within 1 second, while its live
  connection has been down for more than 5 seconds, or while the database's migrations are behind its code.
- **Graceful stop.** On `SIGTERM` a replica fails readiness at once, keeps serving for the drain delay (5 seconds)
  so the load balancer moves away, then finishes its requests within 30 seconds. Clients retry their idempotent
  requests on another replica.
- **Circuit breakers** protect the calls to the identity provider and to Keycloak's admin API, so a slow provider
  does not tie up every replica.

## What the deployment promises

| Promise | Target | Proved by |
| --- | --- | --- |
| Recovery point: changes lost when the database is lost | 5 minutes at most | The restore drill, before each release |
| Recovery time: from the decision to restore to writes open again | 1 hour at most | The same drill |

Every failure the design knows has a runbook: how you notice it, what it affects, what to do, and how you know it
is over. See [the runbooks](../operations/runbooks/README.md).

## See also

[Recover after an outage](../how-to/recover-after-an-outage.md) · [Back up and restore](../operations/back-up-and-restore.md) ·
[Monitor a deployment](../operations/monitor.md) · [ADR 0037: resilience and recovery](../adr/0037-resilience-and-recovery.md) ·
[ADR 0008: fail open](../adr/0008-integration-surfaces-and-fail-open.md)
