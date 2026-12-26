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
    <member> --ticket <ticket>`, on the server host, to make another active person an admin (journaled
    `member.role_changed` as `system` with a fixed reason and the ticket, one reference such as `INC-4711` and never
    free text, which could name the erased admin, D815; every active admin is told in their inbox; refused while
    another active admin exists), then runs the command again. Project grant and team membership removals are line
    kinds of decision 11 (D787).
11. **Sign-in, access, hold and data request changes survive a restore** (amended 2026-12-24). The revocation list
    also carries, as ids only, seven line kinds, and `revocations reapply` applies each as `system` as its service
    does, never turning anything on, granting anything or raising a role: `provider` (a sign-in provider's last
    `identity_provider.disabled` or `.removed` that no `.enabled` follows; a provider the restored organization
    requires stays on, answers `still required`, and every active admin is told to check the sign-in settings),
    `identity_link` (`identity_link.revoked`), `domain` (`domain.removed`), `service_account` (the last
    `service_account.disabled`, its tokens revoked with it), `legal_hold` (the organization's last hold change, set
    or released with a fixed reason that ends with the replaced database's entry, ": journal entry `<seq>` of the
    replaced database, recorded `<time>`"), `grant` (a member's last grant change on a project, removed or lowered only
    when the restored database holds a higher role) and `team` (a member's last membership change in a team, removed
    or lowered the same way). A grant or team change that takes the member's right to work hands their open work
    there to the receiver of the handoff it named, when the restored database holds them as an active person who may
    still take it, else answers revoked again with no successor and every active admin is told. A team's only lead in
    the restored database stays its lead and answers `last lead`: every active admin is told to make another person a
    lead, then change the member again, and the line does not block writes. The revocations, sign-in changes and
    holds run before the erasures, so `erasures reapply` sees the hold the later journal left. A member deactivated
    again with no successor publishes the in-process fact `MemberDeactivatedWithoutHandoff`, on which the member's
    OAuth connector clients get their watermarks and lose their sessions, as at any deactivation. `erasures reapply`
    records the data requests of what it applies, as `system` with a reason text: a held member's erasure request is
    approved ("approved before the restore; waits for the legal hold; erased after the restored moment: journal entry
    `<seq>` of the replaced database, recorded `<time>`", citing the member's `member.erased` entry there), created first
    when the restored database lost it, so the data request job erases the member once the hold ends; a request the
    restored database holds requested or approved is approved and completed, both citing the replaced database's
    `member.erased` entry. Requests asked after the restored moment that are still open in the later journal are
    created again by **`baton-server data-requests reapply --since <since> <file>`** (D814), after `erasures
    reapply` and before writes open. `--since` is the restored database's newest journal entry, the `since` the
    restore runbook reads in step 5.1 before any write, in the form `psql` prints it; a `--since` that is missing or
    names no time zone exits 2. The restore's own writes (the revocations and erasures applied again, and each
    request the command creates) move the organization's newest entry to now, so the command never reads it for the
    window. `deploy/postgres/data-requests.sql` lists, as ids only, from an hour before the restored moment,
    first the replaced database's newest journal entry (`{"kind": "head", "seq", "recorded_at"}`), then each request
    whose last entry is `data_request.created` or `.approved` (`{"kind": "data_request", "org", "id", "seq",
    "recorded_at", "request_kind", "member", "approved"}`, the `recorded_at` of its creation). The command refuses
    the whole list (exit 2) when any line is not one of these two kinds, `request_kind` is not `export` or `erasure`,
    an id is not a UUID, a `seq` is not positive or a time names no zone, as `revocations reapply` does. A refusal,
    in each of the three restore commands, names only the line and the field it could not read, never the value (for
    example `line 2 is not a data request (request_kind)`, or `(not a JSON object)`), since a value may be an email;
    a legal hold line whose subject is another organization is named by its id. Each line
    runs in a unit of its own as `system` and answers `re-created` (the same id, kind and member, `created_at` the
    listed asked time, so `due_at` keeps the original deadline; journaled `data_request.created` with `asked_at` and
    the reason `asked before the restore: journal entry <seq> of the replaced database, recorded <time>`; every
    active admin gets an inbox notice that refers to it and says when it was approved before the restore), `present`
    (the restored database holds the id), `erased` (the member is erased there: `erasures reapply` applied it), `open
    already` (the member holds another open request of that kind, which the admins answer), `absent` (the
    organization is not there, or the member is not an existing person: a placeholder, an agent or a service account
    never gets one), `out of window` (the asked time is after the head line's time or the database's now, or more
    than an hour before `--since`: nothing changes) or `failed` (logged by kind, organization,
    request id, error class and SQLSTATE only, D816). It never approves: a request approved before the restore comes
    back requested, under a legal hold too, and an admin approves it again, so an edited list cannot erase anyone by
    itself. A re-created export needs no approval, as any export: the job prepares it at once, and the artifact goes
    only to the member, through their own sign-in. The reason and the inbox notice are fixed templates holding ids
    and times only, never text from the list. Exit 0 when no line is `out of window` or `failed`, 1 otherwise, 2 when
    the list is refused; running it twice answers `present` for every line it re-created. `createDataRequest` takes
    no asked time: the API never takes a record's creation time from a caller.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/diagrams/restore-reapply-dark.svg">
  <img src="../images/diagrams/restore-reapply-light.svg" alt="From a database that still holds the journal past the restored moment, three lists of ids go to three commands on the server host, in order: the revocations with sign-in and hold changes, then the erasures, then the open data requests, which come back with their first asked time and are never approved. Writes open once each command exits 0." width="100%">
</picture>

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. pyfly resilience and client modules, pyfly's PostgreSQL outbox, WAL archiving and a timed restore in the release check (chosen) | Uses tested modules; recovery numbers proven each release | **Chosen** |
| B. A message broker for integration events | Durable fan-out, but a new stateful system for one consumer class | Rejected for v1 |
| C. Keeping an ended session's claims for a resume window | Fewer lost claims after a crash, but claims without a live holder block others; a handoff already covers "keep my claims" | Rejected (R52.8) |
| D. Hand-written retry and breaker code | No framework coupling, but duplicates pyfly's tested `resilience` | Rejected (ADR 0028) |

Requests asked after the restored moment (decision 11, D814):

| Option | Trade-off | Verdict |
| --- | --- | --- |
| E. `createDataRequest` takes an operator-only `asked_at` | One endpoint, but the API would take a record's creation time from a caller (ADR 0035 keeps database time), an admin could move a legal deadline, and the operator has no HTTP identity: restore commands run on the server host only | Rejected |
| F. An admin asks again in the console and keeps the deadline by hand | No new code, but `due_at` and its reminders run 30 days from the second ask, later than the member's right, and each request is manual work | Rejected (the runbook's interim step) |
| G. `baton-server data-requests reapply` creates each open request again with its id and asked time, never approving | The deadline and the id stay, one command after the erasures; a new list and command to keep in the restore drill | **Chosen** |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `resumeStep`, `reassignStep` | Elevation: taking over another member's step | Resume only by the step's assignee's own next session; reassign by the run owner or a maintainer with a reason |
| Checkpoint notes | Prompt injection into the next assignee's agent | Framed like every note (`frame()`) |
| Backups | Disclosure of personal data from old backups after erasure | Backups expire with the retention of NFR-10; erasure is re-applied after a restore from the erasure log |
| A restore | Elevation and spoofing: revoked or rotated tokens, revoked devices and delegations, deactivated members and lowered roles live again | `baton-server revocations reapply` before any replica starts, from the later journal; `--all-tokens` when no later journal exists; every console session ended |
| `baton-server admins add` | Elevation: an operator makes an admin outside the console; disclosure: a free-text reason names the erased admin | Server host only, never over HTTP; only when the organization has no other active admin, only for an active person; journaled as `system` with a fixed reason and a `--ticket` reference, never free text; every active admin told in their inbox |
| `revocations reapply` sign-in and hold lines | Tampering: an edited list turns a provider on, lifts a hold or enables an account | No line kind turns anything on except a hold's own last state; a required provider stays on and the admins are told; the list holds ids only, written with umask 077 and deleted after the run |
| `revocations reapply` grant and team lines | Tampering and elevation: an edited list adds or raises a project grant or a team role, removes a team's only lead, or moves a member's open work to someone who may not work there | Applied as `system`, each line only removes or lowers, and only when the restored database holds a higher role (a line whose role is at or above the restored one answers `already revoked`); a team's only lead stays lead (`last lead`, every active admin told, writes not blocked); open work moves only to the receiver the later journal's handoff named when the restored database holds them as another active person who may work there, else nothing moves and every active admin is told (D857); one malformed line refuses the whole list before the server's context starts; ids only, umask 077, deleted after the run (C-DB-14, the threat model's A13) |
| `baton-server data-requests reapply` | Tampering: an edited list moves a deadline or names another member; elevation: it erases someone | A malformed line refuses the whole list, naming the line and the field, never the value; asked times only from an hour before `--since` (the restored database's newest entry, read in runbook step 5.1 before any write; missing or with no time zone, exit 2) to the list's head line and the database's now; existing persons only; the entry cites the replaced database's entry in a fixed template; it never approves, so an admin decides every erasure; ids only, umask 077, deleted after the run; logs carry ids, error class and SQLSTATE only; the server host's audit names who ran it (reviewed by the Security engineer) |

## Consequences

- New operations `postCheckpoint`, `resumeStep` and `reassignStep`; step states keep their values, with
  `unverified` meaning "stopped with a checkpoint."
- The server image sets the shutdown grace and the drain delay; the compose file and the deployment guide document
  them.
- The outbox tables (`pyfly_outbox_*`) move from next release into v1 (data-model.md).
- Every release runs the restore test and the state verification; their timings are release evidence.
- With several workers a replica, readiness's LISTEN reason covers every worker: a probe fails while any worker's
  LISTEN connection has been down for more than 5 seconds, whichever worker answers it, and the supervisor replaces a
  worker whose LISTEN connection stays down 30 seconds while another worker listens (ADR 0057).
- A restore runs three lists in order (revocations with sign-in and hold changes, erasures, data requests), each
  ids only and deleted after its command exits 0; the restore drill and its runbook cover all three.
