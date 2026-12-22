# Test strategy

How firefly baton is tested: what each layer proves, how the end-to-end harness runs baton for real, and which test
proves each end-to-end acceptance criterion and abuse case. Every test must be able to fail for a real bug in the code
it covers (AGENTS.md, "Tests").

## Contents

- [The test pyramid per package](#the-test-pyramid-per-package)
- [What each layer proves](#what-each-layer-proves)
- [The end-to-end harness](#the-end-to-end-harness)
- [Running the suite](#running-the-suite)
- [Platforms and CI](#platforms-and-ci)
- [How a scenario waits for its slice](#how-a-scenario-waits-for-its-slice)
- [Rules for every scenario](#rules-for-every-scenario)
- [Acceptance criteria map](#acceptance-criteria-map)
- [Abuse case map](#abuse-case-map)
- [Gaps and open decisions](#gaps-and-open-decisions)

## The test pyramid per package

| Package | Unit | Property | Integration (Testcontainers) | Contract | End-to-end | Live |
| --- | --- | --- | --- | --- | --- | --- |
| `protocol` | Path normalization, TypeID codec, canonical JSON | Pattern language and overlap, canonical JSON roundtrip | — | `HookEvent` against `openapi.yaml` | Through the CLI and server | — |
| `server` | Domain rules per context (fixed clock) | Claim state machine, overlap, worst-case patterns | Repositories on PostgreSQL 17 with RLS on; Keycloak for OAuth | Every answer against `openapi.yaml`; MCP `structuredContent` equals REST; both MCP versions | Every `[e2e]` criterion | — |
| `sdk` | Request building, error mapping | — | — | Requests and answers against `openapi.yaml` | Through the CLI | — |
| `cli` | Parsers per recorded fixture, renderers, hook latency under 100 ms | Path conversion on every platform | — | Fixture `.event.json` and `.answer.*.json` | Simulated Claude Code and Codex, git hooks | Real `claude -p` and `codex exec` |
| `devkit-import` | Record parsing | — | — | `e2e/contract/devkit/` (parity operations) | Import scenarios | — |
| `console` | Components (Angular) | — | — | Read APIs against `openapi.yaml` | Browser scenarios (AB-15, AB-64) | — |

Owners write the unit, property, integration and contract layers with their code (docs/architecture/layout.md, file
scopes). The QA engineer (Mouse) owns `e2e/**` except `e2e/contract/devkit/` (Migration engineer).

## What each layer proves

- **Unit:** a domain rule decides correctly for one input, with a fixed clock, and without a framework.
- **Property (Hypothesis):** a rule holds over the whole input domain: overlap is symmetric, a canonical form
  roundtrips, the claim state machine never grants two exclusive holders.
- **Integration:** a repository really does what its port promises on PostgreSQL 17, with row-level security and the
  append-only journal guards on; never SQLite or an in-memory stand-in.
- **Contract:** what crosses a boundary matches its written contract: REST answers, MCP tools, hook payloads.
- **End-to-end:** the criterion holds for a person or agent using baton through the real server, PostgreSQL 17,
  Keycloak, the CLI, the git hooks and the MCP client, with two members, three agents and two devices (R20.1).
- **Live:** the real hosts load the baton plugins and obey the answers, on the developer's own plans (R40).

## The end-to-end harness

`e2e/harness/` drives each real thing and observes it from outside; scenarios never reach into the server's code.

| Module | Drives | Proven by |
| --- | --- | --- |
| `postgres` | PostgreSQL 17 through Testcontainers (the compose image), or a native server; prepares a database with `deploy/postgres/install.sql` as the superuser and `alembic upgrade head` as `baton_owner`; the server connects as `baton_app` | `tests/test_postgres.py` |
| `keycloak` | Keycloak through Testcontainers (the compose image) or an external one; the baton realm; people; the authorization code flow with PKCE through the real login form | `tests/test_keycloak.py` |
| `server` | `uv run baton-server` with `PYFLY_*` settings, readiness on `GET /v1/meta`, `baton-server bootstrap`, two or more replicas on one database | `tests/test_server.py` |
| `contract`, `api` | The REST API by operation id from `contracts/openapi.yaml`; idempotency keys and CSRF; every answer validated against its status's schema | `tests/test_contract.py`, `tests/test_api.py` |
| `console` | Console sign-in through the backend for frontend; device approval; the device flow of `baton login` | the scenarios |
| `world` | Acme: organization by bootstrap, team, invitations, projects, bindings, policies and devices, all through the API | the scenarios |
| `cli`, `credentials` | One device's client machine: its own home, `BATON_DATA_DIR`, git configuration, and credential store | `tests/test_cli.py` |
| `hosts` | Claude Code and Codex replaying the recorded payloads of `packages/cli/tests/fixtures/hosts/` with the plugin manifests' commands and timeouts | `tests/test_hosts.py` |
| `gitrepo` | Temporary checkouts with baton's git hooks installed by `baton hooks install --git --repo` | `tests/test_gitrepo.py` |
| `mcp_client` | The reference MCP client on the official SDK over streamable HTTP, for 2025-11-25 and 2026-07-28; OAuth challenges | `tests/test_mcp_client.py` |
| `sse` | The live stream with `Last-Event-ID` | `tests/test_sse.py` |
| `proxy` | A fault-injecting proxy between a client and the server: black hole, reset, refuse, delay | `tests/test_proxy.py` |
| `journal` | An independent verifier of journal exports, written from `contracts/events.md` alone | `tests/test_journal.py` |
| `processes` | Bounded runs killed as a tree; a run's timeout holds even when a process it started keeps the pipes open | `tests/test_processes.py` |

`e2e/live/` adds the real `claude` and `codex` launchers; `tests/test_live_launch.py` proves the Codex hook overrides.

## Running the suite

```bash
uv run pytest e2e/harness/tests          # the harness proves itself (Docker for PostgreSQL and Keycloak)
uv run pytest e2e/scenarios              # the scenarios; those waiting for a slice are strict expected failures
uv run pytest e2e/scenarios --e2e-ignore-waits   # the raw failures of the waiting scenarios
uv run pytest e2e/live --e2e-live        # the real hosts, on your own plans
```

| Variable | Effect |
| --- | --- |
| `BATON_E2E_POSTGRES_URL` | Superuser URL of a native PostgreSQL 17 dedicated to the suite, instead of a container |
| `BATON_E2E_KEYCLOAK_URL`, `BATON_E2E_KEYCLOAK_ADMIN`, `BATON_E2E_KEYCLOAK_ADMIN_PASSWORD` | An external Keycloak instead of a container |

Markers, registered in `e2e/conftest.py`: `criteria(...)` (the ids a test proves), `waits_for(...)`,
`platforms(...)` and `e2e_live`.

## Platforms and CI

Following ADR 0022 decision 12: on Linux, PostgreSQL and Keycloak run in Testcontainers; on the macOS and Windows
runners the job installs PostgreSQL 17 natively and passes `BATON_E2E_POSTGRES_URL`, and the server runs from source.
Windows and macOS run the client scenarios on every pull request and the full subset nightly; tests marked
`platforms("windows")` run only there.

## How a scenario waits for its slice

Scenarios are written before the features. When a scenario reaches something not built yet (an entry point, a route
that answers the framework's own 404, a file of another owner), the harness raises `FeatureMissingError`. The
`waits_for` marker turns exactly that exception into a strict expected failure:

- any other failure stays red, so a wrong answer from a half-built slice fails the run;
- a scenario that passes fails the run until its marker is removed, so a landed slice is noticed at once.

## Rules for every scenario

- One behavior per test, named for it, with the criterion or abuse case in `criteria(...)`.
- Wait for conditions with `eventually`, bounded by the criterion's own limit; never sleep.
- Check time bounds against the server's timestamps (`lease_end`, `recorded_at`), never the test machine's clock.
- Fresh devices per scenario, revoked at the end; a policy change goes through the `policy` fixture, which restores it.
- Read journal filters on a session with that session's member (D51).

## Acceptance criteria map

The 39 criteria marked `[e2e]` in the requirements. **Written** tests exist and wait for the slices named in their
`waits_for` marker; **planned** ones are the next scenarios the e2e step writes. The slice owner builds what the test
needs; the QA engineer (Mouse) writes and keeps the test.

| Criterion | Rule | Test | Status | Slice owner |
| --- | --- | --- | --- | --- |
| AC-1 | R1.2 | `e2e/scenarios/test_contention.py::test_every_claim_carries_the_attribution_chain` | written | Backend engineer (Tank) |
| AC-12 | R4.4, R7.2 | `e2e/scenarios/test_leases.py::test_an_unrenewed_lease_expires_and_the_next_waiter_is_granted`, `e2e/scenarios/test_leases.py::test_the_expiry_and_the_grant_reach_the_live_stream` | written | Backend engineer (Tank) |
| AC-16 | R5.3 | `e2e/scenarios/test_contention.py::test_a_directory_claim_covers_its_files_and_new_ones` | written | Backend engineer (Tank) |
| AC-22 | R6.1, R6.2, R12.1 | `e2e/scenarios/test_contention.py::test_an_enforced_conflict_denies_each_host_with_a_useful_answer`, `e2e/live/test_live_hosts.py::test_claude_code_is_stopped_before_editing_under_a_foreign_claim`, `e2e/live/test_live_hosts.py::test_codex_is_stopped_before_patching_under_a_foreign_claim` | written | Backend engineer (Tank), DevEx engineer (Kid) |
| AC-26 | R35.6, R4.8 | `e2e/scenarios/test_handoffs.py::test_an_accepted_handoff_moves_the_claim_with_a_new_token` | written | Backend engineer (Tank) |
| AC-30 | R7.7 | `e2e/scenarios/test_leases.py::test_a_lead_breaks_a_stale_claim` | written | Backend engineer (Tank) |
| AC-40 | R8.10, R8.11 | `e2e/scenarios/test_fail_open.py::test_fail_open_allows_warns_once_and_replays_in_order` | written | DevEx engineer (Kid) |
| AC-41 | R8.12 | `e2e/scenarios/test_fail_open.py::test_a_replay_never_grants_back_in_time` | written | Backend engineer (Tank) |
| AC-43 | R9.3, R9.4 | `e2e/scenarios/test_journal_integrity.py::test_an_altered_entry_breaks_the_chain_at_that_entry` | written | Backend engineer (Tank) |
| AC-51 | R10.3 | `e2e/scenarios/test_contention.py::test_three_agents_queue_in_arrival_order_with_growing_tokens` | written | Backend engineer (Tank) |
| AC-53 | R11.3 | planned: `test_mcp.py`, MCP `baton_check` against `checkPaths` | planned | AI engineer (Rama-Kandra) |
| AC-56 | R12.1, R29.4 | `e2e/live/test_live_hosts.py::test_claude_code_is_registered_and_briefed_at_start`; planned: `test_sessions.py` for both simulated hosts | written in part | Backend engineer (Tank), Senior engineer (Neo) |
| AC-61 | R12.1, R12.10, R4.5 | `e2e/scenarios/test_leases.py::test_session_end_releases_the_sessions_claims` | written | Backend engineer (Tank) |
| AC-62 | R17.4 | `e2e/scenarios/security/test_ab_09_lost_device_replay.py::test_a_lost_device_stops_working_within_five_seconds` | written | Backend engineer (Tank) |
| AC-65 | R13.3 | `e2e/scenarios/test_git_hooks.py::test_a_commit_under_a_foreign_exclusive_claim_is_stopped_or_warned` | written | DevEx engineer (Kid) |
| AC-66 | R13.4 | `e2e/scenarios/test_git_hooks.py::test_a_commit_is_recorded_with_its_session` | written | DevEx engineer (Kid), Backend engineer (Tank) |
| AC-81 | R20.1, R20.2 | the suite as a required CI job | planned | Release engineer (Link) |
| AC-92 | R24.1 | planned: `test_work_items.py` | planned | Senior engineer (Neo) |
| AC-115 | R32.1, R32.2 | `e2e/contract/devkit/` | planned | Migration engineer (The Trainman) |
| AC-128 | R35.1, R35.10 | `e2e/scenarios/test_handoffs.py::test_handing_off_to_ones_own_next_session` | written | Backend engineer (Tank) |
| AC-140 | R10.3 | planned: `test_notices.py`, hook and MCP `status` | planned | Backend engineer (Tank), AI engineer (Rama-Kandra) |
| AC-141 | R11.6 | planned: `test_mcp.py`; the client for both versions is proven in `e2e/harness/tests/test_mcp_client.py` | planned | AI engineer (Rama-Kandra) |
| AC-144 | R12.8 | `e2e/scenarios/test_git_hooks.py::test_enforcement_holds_when_a_host_hook_fails` | written | DevEx engineer (Kid) |
| AC-155 | R32.12, R32.8 | `e2e/contract/devkit/` | planned | Migration engineer (The Trainman) |
| AC-159 | R38.2 | `e2e/scenarios/security/test_ab_54_token_for_another_audience.py::test_a_token_for_another_audience_gets_the_resource_challenge`; planned: the 403 `insufficient_scope` half | written in part | Security engineer (The Keymaker) |
| AC-160 | R38.3, R38.4 | planned: `test_mcp_oauth.py`; PKCE through the real form is proven in `e2e/harness/tests/test_keycloak.py` | planned | Security engineer (The Keymaker) |
| AC-161 | R38.5, R38.6 | planned: `test_mcp_oauth.py` | planned | AI engineer (Rama-Kandra) |
| AC-165 | R38.9 | planned: `test_mcp_app.py` | planned | AI engineer (Rama-Kandra), Frontend engineer (Trinity) |
| AC-167 | R38.11 | planned: `test_mcp_app.py` | planned | AI engineer (Rama-Kandra), Frontend engineer (Trinity) |
| AC-173 | R39.2, R39.3 | planned: `test_platforms.py`, `platforms("windows")` | planned | DevEx engineer (Kid) |
| AC-178 | R39.6 | planned: `test_platforms.py`, the simulator's `shell` for PowerShell 7, 5.1, cmd.exe and Git Bash | planned | DevEx engineer (Kid) |
| AC-294 | R54.4, R54.5, R54.6 | `e2e/scenarios/test_who_does_what.py::test_replacing_a_responsible_needs_a_reason_is_journaled_and_tells_everyone` | written | Backend engineer (Tank) |
| AC-298 | R55.1, R55.2, R55.3, R55.5 | `e2e/scenarios/test_who_does_what.py::test_a_distribution_by_capability_and_load_is_previewed_before_it_applies`, among people; planned: the same among agents of set capacity | written in part | Backend engineer (Tank) |
| AC-302 | R56.3, R56.4, R56.9 | `e2e/scenarios/test_who_does_what.py::test_a_member_asks_to_take_work_and_the_accountable_accepts` | written | Backend engineer (Tank) |
| AC-309 | R57.1, R57.2, R57.3, R57.5, R16.15 | `e2e/scenarios/test_who_does_what.py::test_the_board_shows_a_plans_items_by_state_with_a_lane_per_person` | written | Backend engineer (Tank), Frontend engineer (Trinity) |
| AC-311 | R57.6 | `e2e/scenarios/test_who_does_what.py::test_a_wip_limit_warns_and_never_blocks` | written | Backend engineer (Tank) |
| AC-324 | R59.2, R59.3 | `e2e/scenarios/test_who_does_what.py::test_a_lead_adds_a_member_from_the_console_and_her_agent_cannot`; planned: the console's sign-in again after 40 minutes (browser) | written in part | Backend engineer (Tank), Frontend engineer (Trinity) |
| AC-327 | R31.6, R59.5, R59.6, R59.7 | `e2e/scenarios/test_who_does_what.py::test_the_team_view_shows_each_person_with_availability_and_load_the_reader_may_see`; planned: each row's agents with their surfaces and capabilities | written in part | Backend engineer (Tank) |
| AC-329 | R24.2 | planned: `test_work_items.py`, a research item's lock renewed by its session's activity on the database clock | planned | Senior engineer (Neo) |

The same scenarios also prove AC-13 (old token rejected), AC-19 (one member's two sessions conflict) and AC-24
(waiters in arrival order).

## Abuse case map

Every case of docs/security/abuse-cases.md whose suite names `e2e`, one scenario each under
`e2e/scenarios/security/`, named for the case id. A case whose control is pending is reported as skipped with its
decision id, never as passed.

| Case | Test | Status | Control owner |
| --- | --- | --- | --- |
| AB-01 | planned: `test_ab_01_reason_reaches_others_framed.py` | planned | Backend engineer (Tank), AI engineer (Rama-Kandra) |
| AB-02 | planned: `test_ab_02_frame_breaking.py` | planned | Backend engineer (Tank) |
| AB-03 | planned: `test_ab_03_invisible_text.py` | planned | Backend engineer (Tank), Frontend engineer (Trinity) |
| AB-04 | planned: `test_ab_04_unframed_fields.py` | planned | Backend engineer (Tank) |
| AB-05 | planned: `test_ab_05_agent_lesson_needs_confirmation.py` (D47, `confirmLesson`) | planned | Senior engineer (Neo) |
| AB-06 | planned: `test_ab_06_long_handoff_context.py` | planned | Backend engineer (Tank) |
| AB-07 | `e2e/scenarios/security/test_ab_07_foreign_session_handle.py::test_posting_events_to_another_members_session_answers_not_found`, `e2e/scenarios/security/test_ab_07_foreign_session_handle.py::test_claiming_through_mcp_with_another_members_handle_answers_not_found` | written | Backend engineer (Tank), AI engineer (Rama-Kandra) |
| AB-08 | `e2e/scenarios/security/test_ab_08_foreign_tokens_in_pre_commit.py::test_a_pre_commit_with_bens_token_and_session_is_still_a_foreign_claim` | written | Backend engineer (Tank) |
| AB-09 | `e2e/scenarios/security/test_ab_09_lost_device_replay.py::test_a_lost_device_stops_working_within_five_seconds` | written | Backend engineer (Tank) |
| AB-10 | planned: `test_ab_10_foreign_baton_url.py`, all three platforms | planned | DevEx engineer (Kid) |
| AB-11 | planned: `test_ab_11_headers_helper_for_another_server.py` | planned | DevEx engineer (Kid) |
| AB-12 | planned: `test_ab_12_copied_device_token.py` (another address through `X-Forwarded-For`) | planned | Backend engineer (Tank) |
| AB-13 | `e2e/scenarios/security/test_ab_13_rotation_reuse.py::test_a_second_rotation_from_the_same_parent_revokes_the_family` | written | Backend engineer (Tank) |
| AB-14 | `e2e/scenarios/security/test_ab_14_revoked_session_token_on_replicas.py::test_a_revoked_session_token_fails_on_every_replica` | written | Backend engineer (Tank) |
| AB-15 | planned: `test_ab_15_device_approval_page.py` (browser) | planned | Backend engineer (Tank), Frontend engineer (Trinity) |
| AB-16 | planned: `test_ab_16_user_code_brute_force.py` | planned | Backend engineer (Tank) |
| AB-17 | planned: `test_ab_17_device_code_flood.py` | planned | Backend engineer (Tank) |
| AB-18 | `e2e/scenarios/security/test_ab_18_replay_with_foreign_installation.py::test_a_replay_with_another_installation_is_refused` | written | Backend engineer (Tank) |
| AB-19 | planned: `test_ab_19_unverified_email_invitation.py` | planned | Backend engineer (Tank) |
| AB-25 | planned: `test_ab_25_connector_header_token.py` | planned | Backend engineer (Tank) |
| AB-26 | planned: `test_ab_26_step_up_for_privileged_operations.py` | planned | Backend engineer (Tank) |
| AB-27 | planned: `test_ab_27_destructive_annotations.py` (`baton_release`, `baton_handoff`, `baton_handoff_respond`, `baton_session_end`) | planned | AI engineer (Rama-Kandra) |
| AB-30 | `e2e/scenarios/test_fail_open.py::test_a_replay_never_grants_back_in_time` | written | Backend engineer (Tank), DevEx engineer (Kid) |
| AB-31 | planned: `test_ab_31_fail_closed.py`, all three platforms | planned | DevEx engineer (Kid) |
| AB-32 | planned: `test_ab_32_slow_server_alert.py` (the proxy's `delay`) | planned | Backend engineer (Tank) |
| AB-33 | planned: `test_ab_33_no_verify_bypass.py` | planned | Backend engineer (Tank), DevEx engineer (Kid) |
| AB-34 | planned: `test_ab_34_overridden_hooks.py` | planned | DevEx engineer (Kid) |
| AB-35 | planned: `e2e/perf/` worst-case patterns | planned | Backend engineer (Tank) |
| AB-36 | planned: `test_ab_36_stream_limits.py` | planned | Backend engineer (Tank) |
| AB-37 | planned: `test_ab_37_stream_after_team_removal.py` | planned | Backend engineer (Tank) |
| AB-38 | planned: `test_ab_38_unauthenticated_initialize.py` | planned | Security engineer (The Keymaker), AI engineer (Rama-Kandra) |
| AB-39 | planned: `e2e/perf/` claim flood | planned | Backend engineer (Tank) |
| AB-40 | planned: `test_ab_40_credential_store.py`, all three platforms | planned | DevEx engineer (Kid) |
| AB-41 | planned: `test_ab_41_planted_launchers.py`, Windows | planned | DevEx engineer (Kid) |
| AB-42 | planned: `test_ab_42_kernel_keyring.py`, Linux | planned | DevEx engineer (Kid) |
| AB-43 | planned: `test_ab_43_windows_paths.py`, Windows | planned | DevEx engineer (Kid) |
| AB-52 | `e2e/scenarios/security/test_ab_52_cross_tenant.py::test_another_organizations_project_does_not_exist_for_acme`, `e2e/scenarios/security/test_ab_52_cross_tenant.py::test_acmes_project_does_not_exist_for_initech` | written | Backend engineer (Tank), Database engineer (Dozer) |
| AB-53 | planned: `test_ab_53_injection_probes.py` (fuzz) | planned | Backend engineer (Tank) |
| AB-54 | `e2e/scenarios/security/test_ab_54_token_for_another_audience.py::test_a_token_for_another_audience_gets_the_resource_challenge` | written | Security engineer (The Keymaker) |
| AB-60 | planned: `test_ab_60_surface_switches.py` | planned | AI engineer (Rama-Kandra) |
| AB-61 | planned: `test_ab_61_log_scan.py` over the run's logs in the `artifacts` folder | planned | Backend engineer (Tank) |
| AB-62 | planned: `test_ab_62_commit_author_email.py` | planned | Backend engineer (Tank) |
| AB-63 | planned: `test_ab_63_erasure.py` | planned | Backend engineer (Tank), Database engineer (Dozer) |
| AB-64 | planned: `test_ab_64_console_markup.py` (browser) | planned | Frontend engineer (Trinity) |
| AB-65 | `e2e/contract/devkit/test_import.py::test_a_modified_importer_sending_a_forged_audit_record_gets_nothing_in`, `e2e/contract/devkit/test_import.py::test_an_audit_record_past_a_reported_break_gets_nothing_in`, `e2e/contract/devkit/test_import.py::test_a_member_cannot_map_another_persons_identity_to_themself` | written | Migration engineer (The Trainman) |
| AB-66 | planned: `test_ab_66_self_approval.py` | planned | Senior engineer (Neo) |
| AB-67 | `e2e/scenarios/test_handoffs.py::test_an_accepted_handoff_moves_the_claim_with_a_new_token` | written | Backend engineer (Tank) |
| AB-68 | planned: `test_ab_68_contributor_policy_and_break.py` | planned | Backend engineer (Tank) |

`e2e/harness/tests/test_traceability.py` keeps both maps true: every listed test exists and names its id in
`criteria(...)`, every `criteria(...)` id is in a map, and every e2e case of abuse-cases.md has a row.

## Gaps and open decisions

- **Keycloak on the macOS and Windows runners.** ADR 0022 names a native PostgreSQL there, not Keycloak, yet every
  scenario signs people in. The harness accepts `BATON_E2E_KEYCLOAK_URL`; the job needs a native Keycloak (Java 21) or
  another way in.
- **AB-07 names `session-not-found`.** The contract's `ProblemType` has `not-found`; the scenarios follow the contract.
- **Timing bounds of AC-40.** "The next two within 50 ms" includes starting a Python process for each hook; the
  scenario asserts it as written.
- **Lease time.** AC-12 runs with the policy's shortest lease (2 minutes): leases use database time, which a scenario
  cannot advance.

See also: [abuse cases](../security/abuse-cases.md), [controls](../security/controls.md),
[hooks contract](../../contracts/hooks.md), [layout](../architecture/layout.md).
