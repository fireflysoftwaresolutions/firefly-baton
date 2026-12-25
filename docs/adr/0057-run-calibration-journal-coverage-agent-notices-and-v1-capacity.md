# ADR 0057: A new run shows its calibration, the project report reads journal coverage, agents see changes of their work, and the capacity of a v1 deployment

- **Status:** Accepted
- **Date:** 2026-12-24
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Senior engineer (Neo)
  builds the calibration and the coverage; the Backend engineer (Tank) the agent notices and the per-check CPU; the
  SRE (Niobe) the release check
- **Applies:** D977 (R28.9, AC-109); D976 (R13.7, R34.5, AC-124, the Metrics' journal coverage); D978 (R54.3, R37.6,
  AC-293); D975 (NFR-1, NFR-6), replacing D961's measurement; D1009 (`getCalibration` counts the same block); D1059,
  D1068, D1076 (rate budgets across workers)
- **Amends:** nothing

## Context

1. **Calibration.** R28.9 has a new run show the median ratio of actual to estimated time of the last 20 finished
   runs of its project and kind of work, and the estimate it suggests. The server computes it at the start, but
   `startRun` answers a `Run`, which has no place for it; only `getCalibration` reads it.
2. **Journal coverage.** R13.7 and R34.5 count commits without a session in a journal coverage metric, the share of
   commits in bound repositories that have a session, with a target of 90% in a team's first month. Nothing reads
   it: only `listResults?unattributed=true` exists.
3. **Agents told of their work.** R54.3 has an agent named consulted or informed get its notice in its next briefing,
   never in its person's inbox. The briefing has no place for it, and baton queues notices per session, while an
   informed agent may have no live session when the work changes.
4. **Capacity.** The release check of NFR-1 measures one replica with one worker (D961). That worker saturates at
   about 45 one-path checks a second, about 22 ms of CPU each, so NFR-6's 100 a second exhausts its pool and checks
   fail. The reference deployment asks only for one or more replicas.

## Decision

1. **`Run.calibration`, in the start's answer only.** `startRun` and `startPlaybookRun` answer the run with
   `calibration`: the median ratio of the last complete block of 20 finished runs of its project and kind of work,
   blocks fixed by each run's first close, and the estimate it suggests (OQ-171). The blocks are the accounting
   estimates' (C-SN-07), never a sliding last 20, so two run starts cannot be subtracted to show one run's time; the
   suggestion is at most 19 runs older than a sliding one would be. `getCalibration` counts the same block (D1009), so
   the start, the read and the ETA agree. Reads of a run leave it out. `baton run start` and `baton playbook start`
   print it on one line (contracts/hooks.md); the MCP tool `baton_playbook_start` answers `startPlaybookRun`'s run
   with it, and `baton_run` reads a run, so it shows none. Runs are numbered by `ended_at`, then by id, so two runs
   that close at the same instant keep one order in every read. A close whose transaction commits after that of a
   run with a later `ended_at` is accepted as it is: until it commits, a reader may see a complete block that holds
   the later run, and after it the earlier run takes that place and the later one moves to the block being filled.
   The change lasts no longer than one transaction (at most the 30-second `transaction_timeout`), swaps one run for
   another rather than adding one, and both answers are medians of 20 under the 3-person minimum. Numbering closes in
   commit order would need a counter per project and kind of work that every close locks, which costs more than the
   instant it removes. The accounting estimates count only final months, which no such close can still change.
2. **`ProjectReport.journal_coverage`.** `reportProject` counts the live commit results recorded in its window (its
   `days`, before now or before `as_of`) in its scope's projects the reader may see, and those attributed to a
   session; `share` is their ratio, null with no commit. The window is the report's, so the rollout target reads as
   `days=30`; the scope is the report's, a project or an initiative. No organization total and no Prometheus metric.
3. **`Briefing.agent_notices`, derived from the journal.** At a session's start, baton reads the journal entries of
   work the session's agent is consulted or informed on, from the start of that agent's previous session up to this
   start: the newest 5, with `counts.agent_notices` for the rest, and none for an agent's first session. Nothing is
   queued, so nothing is delivered twice and nothing reaches the person's inbox for the agent.
4. **A v1 deployment is two replicas of four workers.** The reference deployment runs 2 replicas, each with 4 Uvicorn
   workers (`PYFLY_SERVER_WORKERS=4`, the image's production default) on 4 vCPUs, with a pool of 10 and an overflow of
   5 per worker, and each worker's two LISTEN connections, the live stream's and the lesson cache's: 2 × 4 × (10 + 5 +
   2) = 136 connections, inside `max_connections = 200` with migrations, backups and administration
   (`deploy/postgres/postgresql.baton.conf`, `pyfly.yaml`, the data model's connections). NFR-6's 100 checks a second must hold on one replica, so it holds while the other restarts in an
   upgrade; its burst of 500 a second for a minute holds on both, 250 a second each. The release check stays on the
   free 4-vCPU runner (D987) and measures one replica of 4 workers there, sharing the host with PostgreSQL and the
   load generator, which makes it a pessimistic measure: 100 a second sustained with NFR-1's latencies and no failure
   gates the release (measured: one-path p99 78 ms, a 100,000-path push in 4.1 s). The 250 a second burst share runs
   on the same runner for one minute and stays reported, not gated (D1022): the free runner shares its 4 vCPUs with
   PostgreSQL and the load generator, so a burst verdict there measures the runner more than the server. The one-path
   checks at 100 a second and the 100,000-path push gate the release; gating the burst needs a larger runner, which is
   a cost and a new decision. The target for the burst is at most 12 ms of CPU per one-path check (4 workers at 12 ms
   serve about 330 a second; 250 is 75% of it).

## Options considered

| Decision | Option | Verdict |
| --- | --- | --- |
| Calibration | **A. Optional `Run.calibration` in the start's answer (chosen)**: additive, one schema | Chosen; the field means "at the start" and reads leave it out rather than answer null |
| Calibration | B. A `RunStarted` wrapper: exact, but changes `startRun`'s answer for every client | Rejected |
| Calibration | C. Store it and show it on every read: needs columns for the count and the suppression | Rejected: no reader asks for it after the start |
| Coverage | **A. A field of the project report (chosen)**: read by the people who roll baton out, with the report's window and scope | Chosen |
| Coverage | B. A Prometheus gauge: needs a query per project on a schedule and a label per project | Rejected: a product measure, not an operating one |
| Coverage | C. `baton doctor`: one machine's view | Rejected |
| Agent notices | **A. Derived from the journal at the start (chosen)**: no table, no migration, deterministic | Chosen; the window is between the agent's sessions |
| Agent notices | B. A queue of agent notices: exact delivery, but a table, a writer and a cleanup job | Rejected for v1 |
| Agent notices | C. The person's notices: breaks R54.3, which keeps them out of the person's inbox | Rejected |
| Capacity | **A. 2 replicas × 4 workers, one replica holds the sustained load (chosen)** | Chosen |
| Capacity | B. Keep one worker per replica (D961): 45 a second, far below NFR-6 | Rejected |
| Capacity | C. One replica of 8 workers: the same CPU, but no replica to fail over to | Rejected |

## Consequences

- The Backend engineer's work on the per-check CPU has a budget: at most 12 ms of CPU per one-path check on the
  release check's host, so the burst share can be gated once a runner can measure it.
- `deploy/postgres/postgresql.baton.conf`'s connection arithmetic counts workers: replicas × workers × (pool +
  overflow + 2 LISTEN connections).
- Four workers a replica cost what one process got for free, and the server holds each part. The workers write their
  metrics to one directory that a scrape of any worker sums, so one scrape counts the whole replica; an
  operator-chosen directory is made owner-only, and a start refuses one that another user owns or that its group or
  others can write. Readiness answers for the whole replica: each worker writes its health to that directory every
  second, a probe fails while any worker's LISTEN connection has been down for more than 5 seconds, and after 30
  seconds the supervisor replaces a worker whose LISTEN connection stayed down while another listens, or whose event
  loop stopped writing. The replica stops as one server: the supervisor tells each worker the stop it was told, a
  second stop forces them, and on POSIX a terminal's Ctrl+C reaches the workers only through the supervisor, so one
  Ctrl+C lets requests in flight finish. C-BE-20's budgets that guard unauthenticated or guessing callers (sign-in
  starts, device codes, discovery, the journaled refusals per device, C-BE-38's CSP reports) are split among the
  workers, each the budget over the worker count and at least 1, so a replica never gives a key more than its budget;
  a start refuses more workers than the smallest shared budget has tokens, and `SIGTTIN` adds none past it, while a
  worker started after `SIGTTIN` or `SIGTTOU` takes its share by the new count (D1059, D1068). Mutations,
  `createClaim` and checks, and code entry stay each worker's whole budget: they serve signed-in callers whose
  keep-alive connection reaches one worker, a share would refuse NFR-6's load and make a second device approval wait
  10 minutes, and a user code locks after 5 failed approvals (D1068, D1076). A replica then gives a signed-in caller
  up to 4 times those budgets.
- Journal coverage counts commit results, so a commit nobody's hook reported (no `commit.done`, no `pre-push` of it)
  is in no count; the metric measures what baton saw. A commit made where no hook runs counts once a `pre-push`
  names it: `push.intent` queues it, and baton records it as a commit result without a session shortly after the
  push, within seconds for a few commits and about a minute for 10,000 (contracts/hooks.md "Pushed commits", D1020,
  D1036), once per commit by the commit kind's natural key. It counts once recorded, in the window of its recording,
  which is the window after the push's when the push comes just before a window ends.
- An agent's two sessions that start close together show the same notices; a change that happens during an agent's
  session is shown at its next start.
- A run started with the MCP tool `baton_playbook_start` shows its calibration as `baton playbook start` does; every
  start reads it with one count and one offset read of `progress_runs_calibration_ix`, whichever client starts it.
