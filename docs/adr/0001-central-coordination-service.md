# ADR 0001: One server-authoritative coordination service

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)

## Context

People and their agents on different machines must not change the same file, task or resource at once without
knowing it (spec v4, Problem). Mutual exclusion needs one authority or consensus; the journal must answer "who did
what, with which agent, from which device, in which session" for every change; live presence needs sub-second fan-out.
devkit today coordinates through git pushes to the handoff repository: git latency, races between pushes, one Mac
for sessions, no file leases.

## Decision

baton is one server-authoritative service: leases and state live in PostgreSQL, the journal is written in the same
transactions, and REST, MCP and SSE sit on top. Hooks, the CLI, the SDK, the console and the MCP App are clients.
Clients hold no authority: a client cache may answer that baton is unreachable, never that a claim is granted.

## Options considered

| Option | Correct mutual exclusion | Latency | Non-git resources | Offline | Operations cost | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| A. Central service (chosen) | Yes: one authority with fencing tokens | Milliseconds | Yes (documents, named resources, tasks) | Fail open with a replayed buffer | A service and a database to run | **Chosen** |
| B. Git-native locks (refs or files on a coordination branch, Git LFS locking) | Racy between pushes; no leases | Seconds to minutes | No | Good | None | Rejected: devkit's limits at team scale |
| C. Local-first peers with CRDT sync | No: CRDTs cannot give mutual exclusion | Low locally | Partly | Excellent | Low | Rejected: leases need one authority |
| D. A lock service (etcd, ZooKeeper) next to an app database | Yes | Low | Yes | No | Two stateful systems; the journal and the lock can disagree after a crash | Rejected: the grant and its journal entry must commit together |

## Consequences

- baton becomes a dependency that must fail open gracefully ([ADR 0008](0008-integration-surfaces-and-fail-open.md)).
- One place to trace, one place to authorize, one clock (the database's).
- A local daemon with an offline cache stays a later option; the CLI's outage buffer is the only offline store in v1.
- Multi-region active-active is out of scope; v1 runs stateless replicas on one PostgreSQL.
