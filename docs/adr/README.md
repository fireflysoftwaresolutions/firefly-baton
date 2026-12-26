# Architecture decision records

One record per decision that is hard to reverse, surprising without context, and the result of a real trade-off.
Each names the options it rejected and why. When a decision changes, write a new record that names the old one in
its options and mark the old one superseded.

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](0001-central-coordination-service.md) | One server-authoritative coordination service | Accepted |
| [0002](0002-pyfly-postgresql-uv-workspace.md) | pyfly 26.11.8 on PostgreSQL 17, in a uv workspace monorepo | Accepted |
| [0003](0003-modular-monolith-of-bounded-contexts.md) | One deployable built from bounded-context modules with hexagonal layers | Accepted |
| [0004](0004-state-tables-and-hash-chained-journal.md) | State tables plus a hash-chained journal in the same transaction, checkpoints, outbox | Accepted |
| [0005](0005-lease-model-and-grant-serialization.md) | Lease classes, heartbeats, database clock, global fencing, per-scope advisory locks | Accepted |
| [0006](0006-claim-pattern-language-and-overlap.md) | The claim pattern language, its overlap procedure, exempt paths, the claims map | Accepted |
| [0007](0007-live-fan-out-listen-notify-sse.md) | Live fan-out with an ordered live-event table, LISTEN/NOTIFY and SSE | Accepted |
| [0008](0008-integration-surfaces-and-fail-open.md) | Hooks as guardrails behind one canonical event; enforcement at git and the server; fail open; trust levels | Accepted, amended by 0050 |
| [0009](0009-identity-tokens-and-authentication.md) | OIDC through a BFF for people, baton-hosted device login, baton-issued tokens, runner and delegated tokens | Accepted, amended by 0049 |
| [0010](0010-mcp-server-sessions-and-mcp-app.md) | MCP server on both protocol versions, session handles as arguments, briefing tool and resource, MCP App board | Accepted |
| [0011](0011-multi-tenancy-and-row-level-security.md) | One organization per deployment on a multi-tenant schema with row-level security; project roles | Accepted, amended by 0048 |
| [0012](0012-traceability-in-prov-terms.md) | The trace graph as typed edges in W3C PROV terms; requirement anchors in plans | Accepted, amended by 0032, 0047 and 0056 |
| [0013](0013-cloudevents-envelope.md) | CloudEvents 1.0 as the envelope of live events and, later, webhooks | Accepted |
| [0014](0014-api-versioning-concurrency-idempotency.md) | Path versioning, ETag and If-Match, persisted idempotency keys, cursor pages, problem details | Accepted |
| [0015](0015-devkit-importer-and-backend-contract.md) | A client-side devkit importer over an import API; the devkit backend contract | Accepted, amended by 0025, 0030 and 0047, and by spec P-iiat2zghbmoc (abandon and resume, verified audit records) |
| [0016](0016-personal-data-erasure-and-retention.md) | Salted text commitments, pseudonymization, retention by partition and per organization | Accepted |
| [0017](0017-sessions-lanes-and-host-sessions.md) | Sessions, lanes and host session ids; what a session is in each surface | Accepted |
| [0018](0018-console-and-mcp-app-build.md) | Angular workspace with a shared library; console BFF; the MCP App as a self-contained build | Accepted |
| [0019](0019-packaging-for-agent-hosts.md) | v1 host packages: Claude Code and Codex plugins, one skill, the ChatGPT app, SDK helpers; no Desktop extension | Accepted, amended by 0050 |
| [0020](0020-identifiers.md) | TypeID-style ids for platform records, devkit short ids for items, plans and lessons | Accepted |
| [0021](0021-search-on-postgresql.md) | Search on PostgreSQL full-text and trigram indexes | Accepted |
| [0022](0022-client-platforms.md) | Client platforms macOS, Windows and Linux | Accepted, amended by 0039 and 0054 |
| [0023](0023-individual-plans-only.md) | v1 runs on individual Claude and ChatGPT plans only | Accepted |
| [0024](0024-agent-held-tokens-and-step-up.md) | Tokens agents hold never carry admin; connector header tokens; rotation reuse; replay re-issues | Accepted, amended by 0049 |
| [0025](0025-others-history-and-personal-data-in-shared-records.md) | Others' activity history, personal data out of hashed records, the member's export | Accepted, amended by decision record P-iicxjj155ime (export coverage) |
| [0026](0026-text-that-reaches-agents-and-vendors.md) | One frame and one inline sanitizer for agent text; lesson provenance; what vendors receive | Accepted |
| [0027](0027-pull-request-check.md) | A pull request check outside the member's machine | Accepted |
| [0028](0028-pyfly-native-implementation.md) | pyfly natively in every layer; the domain on pyfly.domain and pyfly.kernel only | Accepted |
| [0029](0029-parked-claims-after-an-accepted-handoff.md) | Parked claims after an accepted handoff, and which session receives them; a count of handoffs counts those named to its reader | Accepted, amended by 0040 and 0052, and on 2026-12-25 by D1127 (counts of handoffs) |
| [0030](0030-console-only-flows-and-imported-lesson-confirmation.md) | The operations of the console-only flows; imported lessons of the importing member | Accepted, amended by D338 (agent-recorded lessons wait) |
| [0031](0031-sources-resources-and-part-claims.md) | Sources of every kind; document parts and dataset partitions as advisory claims; provider ids before URIs | Accepted |
| [0032](0032-results-findings-citations-and-checks-of-every-kind.md) | Results of every kind; findings with citations whose quotes baton hashes and never fetches; independent checks | Accepted |
| [0033](0033-schema-registry-and-versioned-definitions.md) | One schema registry by reference, immutable versions, work item types as data with their prefixes | Accepted |
| [0034](0034-playbooks-and-procedures.md) | Playbooks as declarative versioned procedures, runs pinned to a version, routing by capability | Accepted |
| [0035](0035-determinism-and-state-verification.md) | Declared sort keys, canonical forms, idempotency everywhere, no language model; state verified against the journal | Accepted, amended by 0050, 0051 and 0055 |
| [0036](0036-time-travel-with-history-tables-and-journal-positions.md) | History tables by triggers, journal positions in commit order, `as_of` on every read | Accepted |
| [0037](0037-resilience-and-recovery.md) | Resumption, step checkpoints, graceful shutdown, breakers, the outbox, RPO and RTO, the failure catalog | Accepted |
| [0038](0038-performance-budgets-and-caches.md) | Published budgets, nightly load tests, query plan shapes in CI, caches with exact invalidation | Accepted |
| [0039](0039-baton-watch-companion.md) | `baton watch` for folders that are not git | Accepted |
| [0040](0040-non-file-claims-in-chat-sessions.md) | Chat and Cowork sessions receive and adopt non-file claims; the connector lease class | Accepted |
| [0041](0041-runner-identity-leaves-v1.md) | The cloud runner identity leaves v1 | Accepted |
| [0042](0042-role-scoped-writes-self-service-and-version-usage.md) | Writes non-admin roles may make, self-service profiles, reads by definition version, step approvals in the inbox | Accepted, amended by 0043 |
| [0043](0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md) | Step approvals from a chat through a confirmed tool, maintainer writes in the console, view marks, the build's schema | Accepted, amended by 0047 |
| [0044](0044-plans-decide-who-does-what.md) | Plans hold their work; one assignment rule with RACI roles; previewed distribution; take requests; agents and `person-required`; a session's place | Accepted, amended by 0047 and 0048 |
| [0045](0045-work-board-projects-and-teams.md) | The work board as one read and one move; WIP limits that warn; milestones, a project's time zone and archiving; teams with leads, capacity and availability | Accepted, amended by 0047 and 0048 |
| [0046](0046-fields-the-console-reads-and-connector-cleanup.md) | Fields the console reads, parking any claim on accept, the connector cleanup's roles, choosing an organization at sign-in | Accepted, amended by 0049 |
| [0047](0047-places-person-confirmations-and-chain-breaks.md) | A session's place in every contract, the importer's chain breaks, person confirmations for the device CLI, Claude Desktop as a chat host | Accepted, amended by 0050 |
| [0048](0048-viewers-and-revoking-a-grant.md) | Viewers who read and never write, stated on every operation; a grant's reason; revoking a grant hands its work over; typed changelog changes and step numbers | Accepted |
| [0049](0049-organization-sign-in-through-its-own-identity-provider.md) | Each organization signs in through its own Entra ID, Google Workspace or OIDC provider, directly from baton; verified domains, group mappings, break-glass admins and suspension without SCIM; Keycloak federates to baton for connectors and stands in for the providers in tests | Accepted, amended by 0051 and 0052 |
| [0050](0050-codex-setup-sdk-sessions-confirmed-approvals-and-run-versions.md) | Codex gets its hooks and MCP server from `baton hooks install --codex`; SDK sessions as async context managers without a buffer; approvals and grant removal confirmed from the device CLI; a run's version counts only its own changes | Accepted |
| [0051](0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md) | Refused sign-ins in the journal; http issuers only for the emulation's hosts; requiring a provider moves no suspension deadline; `item.lock_changed` keeps state verification true; one 2,000-character limit and cut order for the session-start text | Accepted, amended by 0052 |
| [0052](0052-what-a-revocation-ends-and-a-members-email-at-a-join.md) | A revocation ends the revoked credential's sessions and every claim they hold, carried ones included, while parked claims and locks stay with the member; the receiver of a handoff that lost claims gets one notice; an identity with an active member's email joins nobody and is pointed to a link | Accepted |
| [0053](0053-the-broker-signs-es256-until-a-post-quantum-signature-is-usable.md) | The broker's ID tokens stay ES256 on P-256 in v1; ES384 is no step on the way, and the move goes to ML-DSA once JOSE, the signer library and Keycloak all accept it | Accepted |
| [0054](0054-clients-ship-from-the-github-release-never-an-index.md) | The clients ship from the GitHub release and never from a package index: wheels that name each other by URL and hash, install scripts that check every file's hash, cloud setups and programs on the same files, attested releases that cannot change | Accepted |
| [0055](0055-request-digests-in-full-rfc-8785-estimates-per-item-mention-links-and-kinds-without-claims.md) | Request bodies hash in full RFC 8785 from `baton_protocol`, with a bytes fallback and no confirmation for a body without that form; estimates per work item, with every row suppressed when a difference between rows would show fewer than 3 people; a mention in a comment links to the comment; a check of a kind the policy does not coordinate answers `no_claim_required` | Accepted |
| [0056](0056-documents-need-claims-by-default-and-requirement-ids-in-table-rows.md) | Documents and their parts need claims in the server's default policy; a table row whose first cell is a requirement or criterion id is an anchor | Accepted |
| [0057](0057-run-calibration-journal-coverage-agent-notices-and-v1-capacity.md) | A new run's answer carries its calibration; the project report reads journal coverage; an agent's briefing lists changes of work it is consulted or informed on, from the journal; a v1 deployment is two replicas of four workers, and one replica holds the sustained load | Accepted |
| [0058](0058-accounting-reads-take-one-calendar-month.md) | The accounting reads take one calendar month of the organization's time zone; a month's estimates carry numbers once it is final, 7 days after it ends; kinds of work count fixed blocks of 20; a time report's total cannot be subtracted from its groups or from the day before; a narrower read, an estimates row and an item's spent time number only whole cells; a group of agent kind numbers only where every kind's part of each cell may be shown, and the export holds the total, the agent kinds and a project's estimates rows | Accepted, amended on 2026-12-25 by D1121 and D1135 (agent kinds, export rows) |
