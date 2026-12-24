# ADR 0037: Resilience and recovery: resumption, checkpoints, graceful shutdown, breakers, the outbox, RPO and RTO

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v9, R52) and the tech lead (Morpheus), D84; designed by the Software architect
  (The Architect); Backend engineer (Tank), Database engineer (Dozer) and the Release engineer (Link) informed; the
  Operations and Incident roles own the runbooks
- **Applies:** R52, NFR-5, NFR-7, NFR-9
- **Amends:** [ADR 0004](0004-state-tables-and-hash-chained-journal.md) (the outbox in v1),
  [ADR 0017](0017-sessions-lanes-and-host-sessions.md) (resumption), [ADR 0028](0028-pyfly-native-implementation.md)
  (pyfly `resilience`, `client` and `eda` outbox)

## Context

No single failure may lose accepted work (R52): a replica, the database connection, a client process, the host, an
agent or a person may stop in the middle of anything. Much is in place (stateless replicas, idempotency keys, the
outage buffer, fail open); what is missing is resuming a session after a crash, checkpointing a step so someone else
can finish it, graceful shutdown, circuit breakers on outbound calls, the outbox for integration events, and a
tested recovery with its numbers and runbooks.

Forces:

- **Requirements:** health and readiness, readiness failing without PostgreSQL (R52.1); shutdown within a 30-second
  grace (R52.2); a stopped transaction leaves nothing, and its retry has one effect (R52.3); timeouts, retries with
  backoff and a circuit breaker on every outbound call (R52.4); the outbox in the change's transaction, delivered at
  least once (R52.5); resumption of a session that has not ended, with the buffer replayed in order (R52.6);
  checkpoints of running steps and activities (R52.7); resume or reassign after the session ends (R52.8); RPO 5
  minutes and RTO 1 hour, proven by a restore test before each release (R52.9, NFR-5); a runbook for every failure
  the threat model and the operations analysis list (R52.10).
- **What must not change:** fail open by default (R8.10), claims of an ended session are not kept except through a
  handoff (R52.8), the hook budget (NFR-4).

## Decision

1. **Health and readiness.** The actuator's `/health/live` answers while the process runs; `/health/ready` fails
   while PostgreSQL does not answer `SELECT 1` within 1 second, while the LISTEN connection is down for more than 5
   seconds, while migrations are behind the code, and from the first second of shutdown. Both are on the internal
   port only.
2. **Graceful shutdown.** On `SIGTERM` a replica fails readiness at once, stops accepting connections after the load
   balancer's drain delay (5 seconds by default), lets in-flight requests finish within the grace (30 seconds), ends
   SSE connections with a `baton.stream.reload` event so clients reconnect elsewhere, stops the scheduler after its
   current job (each job is one transaction or a resumable batch), and rolls back what is still open at the end of
   the grace. pyfly's lifecycle (`@pre_destroy`) drives the order.
3. **Session resumption.** A session that is active, idle or stale (not ended) resumes on the next call with its
   token: the call itself is the heartbeat, a stale session returns to active and re-adopts nothing it lost. The CLI,
   the hook process, `baton watch` and the SDK keep the session handle and the outage buffer in the device's state
   directory; after a crash the next call resumes and replays the buffer in `client_seq` order (UC-11). A session
   that ended answers 409 `session-ended`, and the client starts a new one.
4. **Checkpoints.** A running step or activity records a checkpoint on every progress note, result, claim change
   and on `postCheckpoint` (a resume note of up to 2,000 characters, R52.7): the step's progress, its results and
   claims at that moment, and the note, as a `run_step_checkpoints` row and a `step.checkpointed` entry.
5. **Resume and reassign.** When the session that runs a step ends without closing it, the step becomes
   `unverified` with its last checkpoint (R52.8). The member's next session in the project names it in the briefing,
   and `resumeStep` (`baton step resume`, `baton_run_step` with `resume`) restarts it in that session from the
   checkpoint; or the run owner or a maintainer calls `reassignStep` with a reason, and the new assignee starts from
   the checkpoint. Claims of the ended session are released as usual; only a handoff carries claims.
6. **Outbound calls.** Every outbound call (the identity provider, the checkpoint sink, telemetry export, webhook
   targets next release) goes through a pyfly `@http_client` with a timeout (connect 2 s, read 5 s), at most 3 retries
   with exponential backoff and jitter on idempotent requests, a bulkhead, and a `CircuitBreaker` (opens after 5
   failures in 30 seconds, half-open after 30 seconds); while open the call fails at once and the metric
   `baton_breaker_open{dependency}` is 1 (R52.4). Database calls retry only on serialization failures and deadlocks
   (`40001`, `40P01`), at most 3 times, inside a new transaction with the same idempotency key.
7. **The outbox.** Integration events (journal entries mapped to CloudEvents, ADR 0013) are written to pyfly's
   PostgreSQL outbox in the change's transaction and delivered at least once by a relay; each event's id is its
   journal entry id, so consumers remove duplicates. The live stream stays on `live_events` (ordered, ADR 0007).
8. **RPO and RTO.** Continuous WAL archiving with `archive_timeout = 60s` and a base backup every day give a
   recovery point under 5 minutes; a restore of the latest base backup plus WAL replay on a standby host, then
   `baton verify state` and the journal verification, gives a recovery time under 1 hour at the NFR-6 scale. The
   release check restores the previous night's backup into a scratch environment, times it, and fails above either
   number (R52.9).
9. **The failure catalog.** `docs/operations/runbooks/` holds one runbook per failure, each with detection (the
   alert or symptom), impact, steps and verification; the release check fails when a catalog entry has no runbook
   (R52.10). The catalog (overview.md) covers: PostgreSQL down or failing over, a replica crash, a stuck migration,
   the LISTEN connection lost, the live lock saturated, the sweeper stopped, the identity provider down, the
   checkpoint sink unreachable, a journal verification failure, a state verification disagreement, disk full on the
   database, a leaked or stolen token, a device lost, a clock jump on the database host, the outbox backlog growing,
   a restore, and the client side: baton unreachable (fail open), a full outage buffer, a corrupt local state.
10. **Revocations and erasures survive a restore** (amended 2026-12-24). A restore to a moment before a revocation
    would make revoked and rotated tokens work again, and bring back revoked devices and delegations, members
    deactivated after it, lowered roles and earlier connector watermarks. Before any replica starts, the restore
    therefore applies them again, as it applies erasures again: `deploy/postgres/revocations.sql`, run on a database
    that still holds the journal past the restored moment (the replaced database, or a copy restored to the end of
    the WAL archive), lists, as ids only, token revocations and rotations, device and delegation revocations, each
    member's last deactivation and last role change, and the connector revocation watermarks, from an hour before
    the restored moment. `baton-server revocations reapply <file>` applies each as `system`, answering per line
    revoked again, already revoked, absent, revoked again with no successor (the admins are told) or last admin; it
    never raises a role, and it ends every console session, since sign-outs are not journaled. When no database
    holds the journal past the restored moment, `--all-tokens` is required instead: it revokes every token, moves
    every OAuth connector watermark to now and ends every console session, so every device, agent, runner and
    service account enrolls again. `baton-server erasures reapply` deactivates a member under a legal hold at once,
    and only the erasure waits for the hold. When a member a restore erases or deactivates again is the only active
    admin, both commands answer last admin and change nothing; the operator runs `baton-server admins add <org>
    <member> --reason`, on the server host, to make another active person an admin (journaled `member.role_changed`
    as `system` with the reason, refused while another active admin exists), then runs the command again. Project
    grant removals follow as a later line kind (B-iidz9k438ckt, D787).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. pyfly resilience and client modules, pyfly's PostgreSQL outbox, WAL archiving and a timed restore in the release check (chosen) | Uses tested modules; recovery numbers proven each release | **Chosen** |
| B. A message broker for integration events | Durable fan-out, but a new stateful system for one consumer class | Rejected for v1 |
| C. Keeping an ended session's claims for a resume window | Fewer lost claims after a crash, but claims without a live holder block others; a handoff already covers "keep my claims" | Rejected (R52.8) |
| D. Hand-written retry and breaker code | No framework coupling, but duplicates pyfly's tested `resilience` | Rejected (ADR 0028) |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `resumeStep`, `reassignStep` | Elevation: taking over another member's step | Resume only by the step's assignee's own next session; reassign by the run owner or a maintainer with a reason |
| Checkpoint notes | Prompt injection into the next assignee's agent | Framed like every note (`frame()`) |
| Backups | Disclosure of personal data from old backups after erasure | Backups expire with the retention of NFR-10; erasure is re-applied after a restore from the erasure log |
| A restore | Elevation and spoofing: revoked or rotated tokens, revoked devices and delegations, deactivated members and lowered roles live again | `baton-server revocations reapply` before any replica starts, from the later journal; `--all-tokens` when no later journal exists; every console session ended |
| `baton-server admins add` | Elevation: an operator makes an admin outside the console | Server host only, never over HTTP; only when the organization has no other active admin, only for an active person; journaled as `system` with the operator's reason |

## Consequences

- New operations `postCheckpoint`, `resumeStep` and `reassignStep`; step states keep their values, with
  `unverified` meaning "stopped with a checkpoint."
- The server image sets the shutdown grace and the drain delay; the compose file and the deployment guide document
  them.
- The outbox tables (`pyfly_outbox_*`) move from next release into v1 (data-model.md).
- Every release runs the restore test and the state verification; their timings are release evidence.
