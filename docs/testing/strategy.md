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
- [Criteria for rules that had none](#criteria-for-rules-that-had-none)
- [Decision deadline and import map criteria](#decision-deadline-and-import-map-criteria)
- [Other v1 criteria](#other-v1-criteria)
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
  Keycloak, the CLI, the git hooks and the MCP client, with two members, three agents and two devices.
- **Live:** the real hosts load the baton plugins and obey the answers, on the developer's own plans.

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

### Organization sign-in

`e2e/org_sign_in/` proves organization sign-in against Keycloak realms that stand in for each provider kind (ADR 0049 decision 15). It
reuses the harness's PostgreSQL, Keycloak and server modules. Each scenario runs on a deployment of its own: a server
on a clone of one migrated template database, whose deployment provider is the `operator` realm, so no scenario meets
another's people, providers or domains. The rest of the suite keeps its server on the `baton` realm.

| Module | Drives | Proven by |
| --- | --- | --- |
| `realms` | The five realm files of `deploy/keycloak/` imported with their placeholders filled; sign-in through the login and OTP forms; the provider's own changes (an account's groups, its second factor, removal, an ID token for another audience or already expired) | `test_realms.py`: each realm emits its provider's claims |
| `txt_dns` | A DNS server on loopback that answers the TXT records an organization publishes, for `verifyDomain` | `test_txt_dns.py` |
| `world` | The scenario's organizations by bootstrap and invitations; the admin's steps on the Sign-in page; links; device login | the scenarios |

The sign-in server runs with the test profile's emulation settings: `baton.identity.emulation.entra-authority`
(`<keycloak>/realms`), `baton.identity.emulation.google-issuer` (the `google` realm),
`baton.identity.emulation.insecure-issuers` and `baton.identity.private-issuers` (the Keycloak host, plain http on
loopback), and `baton.identity.dns.nameservers` (the TXT server). The prod profile refuses to start with any
emulation setting.

## Running the suite

```bash
uv run pytest e2e/harness/tests          # the harness proves itself (Docker for PostgreSQL and Keycloak)
uv run pytest e2e/scenarios              # the scenarios; those waiting for a slice are strict expected failures
uv run pytest e2e/org_sign_in            # organization sign-in: the stand-in realms and their scenarios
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
- Read journal filters on a session with that session's member.

## Acceptance criteria map

The 78 criteria marked `[e2e]` in the requirements. **Written** tests exist and run; **written, waits** tests exist
and wait for the slice named in their `waits_for` marker; **planned** ones are the next scenarios the e2e step
writes; **missing** ones have no test yet, and the row says why: what the server does not do yet, or what the
harness cannot drive yet. The slice owner builds what the test needs; the QA engineer (Mouse) writes and keeps the
test.

| Criterion | Test | Status | Slice owner |
| --- | --- | --- | --- |
| AC-1 | [`e2e/scenarios/test_contention.py::test_every_claim_carries_the_attribution_chain`](../../e2e/scenarios/test_contention.py) | written | Backend engineer (Tank) |
| AC-12 | [`e2e/scenarios/test_leases.py::test_an_unrenewed_lease_expires_and_the_next_waiter_is_granted`](../../e2e/scenarios/test_leases.py), [`e2e/scenarios/test_leases.py::test_the_expiry_and_the_grant_reach_the_live_stream`](../../e2e/scenarios/test_leases.py) | written | Backend engineer (Tank) |
| AC-16 | [`e2e/scenarios/test_contention.py::test_a_directory_claim_covers_its_files_and_new_ones`](../../e2e/scenarios/test_contention.py) | written | Backend engineer (Tank) |
| AC-22 | [`e2e/scenarios/test_contention.py::test_an_enforced_conflict_denies_each_host_with_a_useful_answer`](../../e2e/scenarios/test_contention.py), [`e2e/live/test_live_hosts.py::test_claude_code_is_stopped_before_editing_under_a_foreign_claim`](../../e2e/live/test_live_hosts.py), [`e2e/live/test_live_hosts.py::test_codex_is_stopped_before_patching_under_a_foreign_claim`](../../e2e/live/test_live_hosts.py) | written | Backend engineer (Tank), DevEx engineer (Kid) |
| AC-26 | [`e2e/scenarios/test_handoffs.py::test_an_accepted_handoff_moves_the_claim_with_a_new_token`](../../e2e/scenarios/test_handoffs.py), [`e2e/scenarios/test_document_handoff.py::test_a_document_section_is_claimed_handed_off_and_accepted_in_the_receivers_chat_session`](../../e2e/scenarios/test_document_handoff.py) (the README quick start: a section of a SharePoint document, through two Claude connectors) | written | Backend engineer (Tank) |
| AC-30 | [`e2e/scenarios/test_leases.py::test_a_lead_breaks_a_stale_claim`](../../e2e/scenarios/test_leases.py) | written | Backend engineer (Tank) |
| AC-40 | [`e2e/scenarios/test_fail_open.py::test_fail_open_allows_warns_once_and_replays_in_order`](../../e2e/scenarios/test_fail_open.py) | written | DevEx engineer (Kid) |
| AC-41 | [`e2e/scenarios/test_fail_open.py::test_a_replay_never_grants_back_in_time`](../../e2e/scenarios/test_fail_open.py) | written | Backend engineer (Tank) |
| AC-43 | [`e2e/scenarios/test_journal_integrity.py::test_an_altered_entry_breaks_the_chain_at_that_entry`](../../e2e/scenarios/test_journal_integrity.py) | written | Backend engineer (Tank) |
| AC-51 | [`e2e/scenarios/test_contention.py::test_three_agents_queue_in_arrival_order_with_growing_tokens`](../../e2e/scenarios/test_contention.py) | written | Backend engineer (Tank) |
| AC-53 | [`e2e/scenarios/test_chat_first.py::test_mcp_and_rest_give_the_same_conflict_answer`](../../e2e/scenarios/test_chat_first.py) | written | AI engineer (Rama-Kandra) |
| AC-56 | [`e2e/live/test_live_hosts.py::test_claude_code_is_registered_and_briefed_at_start`](../../e2e/live/test_live_hosts.py); planned: `test_sessions.py` for both simulated hosts | written in part | Backend engineer (Tank), Senior engineer (Neo) |
| AC-61 | [`e2e/scenarios/test_leases.py::test_session_end_releases_the_sessions_claims`](../../e2e/scenarios/test_leases.py) | written | Backend engineer (Tank) |
| AC-62 | [`e2e/scenarios/security/test_ab_09_lost_device_replay.py::test_a_lost_device_stops_working_within_five_seconds`](../../e2e/scenarios/security/test_ab_09_lost_device_replay.py) | written | Backend engineer (Tank) |
| AC-65 | [`e2e/scenarios/test_git_hooks.py::test_a_commit_under_a_foreign_exclusive_claim_is_stopped_or_warned`](../../e2e/scenarios/test_git_hooks.py) | written | DevEx engineer (Kid) |
| AC-66 | [`e2e/scenarios/test_git_hooks.py::test_a_commit_is_recorded_with_its_session`](../../e2e/scenarios/test_git_hooks.py) | written | DevEx engineer (Kid), Backend engineer (Tank) |
| AC-81 | the suite as a required CI job | planned | Release engineer (Link) |
| AC-92 | [`e2e/scenarios/test_item_locks.py::test_ben_starting_an_item_on_his_branch_holds_its_lock_for_eight_hours_linked_to_the_branch`](../../e2e/scenarios/test_item_locks.py) | written | Senior engineer (Neo) |
| AC-115 | [`e2e/contract/devkit/test_import.py::test_a_work_item_keeps_its_id_state_and_history_without_a_live_lock`](../../e2e/contract/devkit/test_import.py) (one changelog line per version with its original time, each marked imported; the source file and commit are the import's, not each line's) | written | Migration engineer (The Trainman) |
| AC-128 | [`e2e/scenarios/test_handoffs.py::test_handing_off_to_ones_own_next_session`](../../e2e/scenarios/test_handoffs.py) | written | Backend engineer (Tank) |
| AC-140 | [`e2e/scenarios/test_chat_first.py::test_agents_hear_of_a_teammates_claim_on_their_place_at_their_next_call_and_never_before`](../../e2e/scenarios/test_chat_first.py) | written | Backend engineer (Tank) |
| AC-141 | [`e2e/scenarios/test_chat_first.py::test_both_mcp_versions_list_the_same_tools_and_give_the_same_conflict`](../../e2e/scenarios/test_chat_first.py) | written | AI engineer (Rama-Kandra) |
| AC-144 | [`e2e/scenarios/test_git_hooks.py::test_enforcement_holds_when_a_host_hook_fails`](../../e2e/scenarios/test_git_hooks.py) | written | DevEx engineer (Kid) |
| AC-155 | [`e2e/contract/devkit/test_parity.py::test_every_operation_of_the_parity_table_has_a_test_here`](../../e2e/contract/devkit/test_parity.py) (every operation of ADR 0015's parity table is called by a test of the file, and the table has its 25 rows), then one test per row, against the real server, each answer checked against the contract and the effect read back: [`e2e/contract/devkit/test_parity.py::test_dev_task_add_creates_a_backlog_item`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_task_start_takes_the_lock_linked_to_the_branch`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_task_release_gives_the_lock_back`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_task_done_block_unblock_cancel_reopen_move_and_edit`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_task_delegate_gives_the_item_to_a_teammate`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_task_reconcile_lists_and_applies_the_fixes`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_task_show_reads_the_item_and_its_history`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_pr_merge_closes_the_branchs_items`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_plan_new_revise_approve_supersede_and_the_drift_check`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_note_set_and_the_handoff_note_sections`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_handoff_log_writes_a_session_line`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_a_session_starts_beats_shows_in_presence_and_ends`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_the_status_block_is_posted_as_the_projects_latest`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_progress_starts_steps_notes_assigns_and_ends_a_run`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_a_crew_lane_starts_and_ends`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_crew_ask_answer_decide_withdraw_and_messages`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_lesson_add_recur_anchor_supersede_retire_merge_and_recall`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_session_claim_holds_and_releases_a_named_resource`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_session_tell_ask_and_answer`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_team_standup_report_and_overview_read_the_project`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_time_and_the_estimate_calibration`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_delivery_reads_and_applies_the_policy`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_an_initiative_is_created_joined_and_kept`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_the_operations_log_reports_a_devkit_operation`](../../e2e/contract/devkit/test_parity.py), [`e2e/contract/devkit/test_parity.py::test_dev_watch_waits_on_the_live_stream`](../../e2e/contract/devkit/test_parity.py) | written | Migration engineer (The Trainman) |
| AC-159 | [`e2e/scenarios/security/test_ab_54_token_for_another_audience.py::test_a_token_for_another_audience_gets_the_resource_challenge`](../../e2e/scenarios/security/test_ab_54_token_for_another_audience.py); planned: the 403 `insufficient_scope` half | written in part | Security engineer (The Keymaker) |
| AC-160 | [`e2e/scenarios/test_chat_first.py::test_the_reference_client_signs_in_with_pkce_and_a_token_for_another_audience_is_refused`](../../e2e/scenarios/test_chat_first.py) (the vendor's discovery, registration, broker sign-in and PKCE exchange, e2e/harness/connector_oauth.py) | written | Security engineer (The Keymaker) |
| AC-161 | [`e2e/scenarios/test_chat_first.py::test_a_chat_agents_claim_is_attributed_to_its_connector`](../../e2e/scenarios/test_chat_first.py) | written | AI engineer (Rama-Kandra) |
| AC-165 | [`e2e/scenarios/test_chat_first.py::test_the_board_is_served_as_an_mcp_app`](../../e2e/scenarios/test_chat_first.py) | written | AI engineer (Rama-Kandra), Frontend engineer (Trinity) |
| AC-167 | [`e2e/scenarios/test_chat_first.py::test_a_handoff_is_accepted_on_the_board`](../../e2e/scenarios/test_chat_first.py); the board's choice and write in the host: `console/e2e/live-board.spec.ts` ("accepts a handoff from the keyboard, through the host, and moves focus to who works here") | written | AI engineer (Rama-Kandra), Frontend engineer (Trinity) |
| AC-173 | [`e2e/scenarios/test_windows_hooks.py::test_a_windows_path_in_another_case_meets_bens_linux_claim`](../../e2e/scenarios/test_windows_hooks.py) (Ana's checkout under `Users\Ana María\payments`, her Codex names `c:\…\Src\API\Users.py`; the hook sends `Src/API/Users.py` and the check denies with Ben's claim; `platforms("windows")`, so it runs on the windows-latest e2e job) | written | DevEx engineer (Kid) |
| AC-178 | [`e2e/scenarios/test_windows_hooks.py::test_the_hooks_deny_the_edit_from_every_windows_shell_within_the_budget`](../../e2e/scenarios/test_windows_hooks.py) (Codex's hooks through PowerShell 7, Windows PowerShell 5.1, cmd.exe and Git Bash, each denied with AC-22's answer within NFR-4's 1.5 s past the shell's own start), [`e2e/scenarios/test_windows_hooks.py::test_claude_codes_hook_and_gits_pre_commit_deny_on_windows`](../../e2e/scenarios/test_windows_hooks.py) (Claude Code's exec-form hook, then git's pre-commit); `platforms("windows")`, so they run on the windows-latest e2e job | written | DevEx engineer (Kid) |
| AC-181 | [`e2e/scenarios/test_chat_first.py::test_a_connector_token_is_shown_once_and_works_as_a_header`](../../e2e/scenarios/test_chat_first.py); the console's form, its preselected scopes and the secret shown once: `console/e2e/devices.spec.ts` ("makes a connector token, shows it once, and clears it") | written | Security engineer (The Keymaker), Frontend engineer (Trinity) |
| AC-184 | [`e2e/scenarios/test_lessons.py::test_an_agents_lesson_reaches_only_its_author_until_a_person_confirms_it`](../../e2e/scenarios/test_lessons.py) | written | Senior engineer (Neo) |
| AC-186 | [`e2e/scenarios/test_step_up.py::test_a_removal_from_a_console_signed_in_16_minutes_ago_is_refused_and_ben_stays_a_member`](../../e2e/scenarios/test_step_up.py) (the harness ages the console sign-in, `BatonDatabase.age_console_sign_in`), `console/e2e/members.spec.ts` ("removes a member only after a fresh sign-in, keeping the reason and the successor, and runs it once (AC-186)", on the console's fixture world) | written | Security engineer (The Keymaker), Frontend engineer (Trinity) |
| AC-187 | [`e2e/scenarios/test_admin_login.py::test_only_an_admin_approves_an_admin_login_and_its_hour_long_token_works_in_the_api_and_not_at_mcp`](../../e2e/scenarios/test_admin_login.py) (over the API, as `baton login --admin` sends it); the approval page for a member who is not an admin: [`console/e2e/device.spec.ts`](../../console/e2e/device.spec.ts) ("tells a member who is not an admin that only admins approve admin rights") | written | Security engineer (The Keymaker) |
| AC-188 | [`e2e/scenarios/test_history_window.py::test_an_auditor_gives_a_reason_to_read_an_older_session_and_a_lead_is_told_why_not`](../../e2e/scenarios/test_history_window.py) (Ida Novak, and Cara Lind as the lead, D575; the session ends moved back by hand); the console's sentence in `console/e2e/trace.spec.ts` | written | Backend engineer (Tank) |
| AC-190 | [`e2e/scenarios/test_chat_first.py::test_an_accept_names_another_live_session_of_the_receiver`](../../e2e/scenarios/test_chat_first.py) | written | Backend engineer (Tank), AI engineer (Rama-Kandra) |
| AC-193 | [`e2e/scenarios/test_parked_claims.py::test_a_claim_parked_for_ben_waits_for_his_next_coding_session_and_cara_stays_first`](../../e2e/scenarios/test_parked_claims.py) (the parked claim gets a new token no session holds, as docs/architecture/claims.md's token table says, where the criterion says no token) | written | Backend engineer (Tank) |
| AC-194 | [`e2e/scenarios/test_parked_claims.py::test_a_claim_parked_for_ben_that_no_session_takes_lapses_at_the_maximum_hold_and_cara_gets_it`](../../e2e/scenarios/test_parked_claims.py) (the policy's least maximum hold, 15 minutes, stands for the criterion's 8 hours; the scenario moves the parked claim's end by hand, on the database's clock, and the server's own jobs warn Ben and lapse the claim to Cara) | written | Backend engineer (Tank) |
| AC-197 | [`e2e/contract/devkit/test_import.py::test_the_reports_say_whom_the_lessons_reach_and_split_the_waiting_ones`](../../e2e/contract/devkit/test_import.py) (the report's reach and split, for the dry run and the import, against the real server; the CLI's sentence: `packages/cli/tests/test_import_command.py::test_the_report_says_whom_the_imported_lessons_reach_in_ac_197s_words`) and [`e2e/contract/devkit/test_import.py::test_anas_lessons_arrive_confirmed_by_her_and_reach_ben_while_the_waiting_ones_reach_no_other_member`](../../e2e/contract/devkit/test_import.py) (Ana's lesson is confirmed by her at the import's time and reaches Ben's recall when an anchor matches; her agent's waiting lesson and a placeholder's reach him not) | written | Migration engineer (The Trainman) |
| AC-201 | [`e2e/scenarios/test_work_without_git.py::test_a_project_with_no_repository_takes_an_item_a_claim_and_a_finding_and_briefs_the_next_session`](../../e2e/scenarios/test_work_without_git.py) (through Ana's Claude Cowork connector; the item is in her Now, which the briefing lists) | written | Senior engineer (Neo) |
| AC-203 | [`e2e/scenarios/test_synced_folder.py::test_bens_save_in_his_synced_folder_meets_anas_claim_on_the_library_document`](../../e2e/scenarios/test_synced_folder.py) | written | DevEx engineer (Kid) |
| AC-206 | [`e2e/scenarios/test_document_sections.py::test_bens_agent_waits_behind_anas_section_is_granted_another_and_the_whole_document_waits_behind_both`](../../e2e/scenarios/test_document_sections.py) (D519: the whole document counts Ben's own earlier waiter) | written | Backend engineer (Tank) |
| AC-209 | [`e2e/scenarios/test_dataset_versions.py::test_bens_refresh_waits_for_anas_analysis_and_v13_marks_her_analysis_of_v12_and_its_report`](../../e2e/scenarios/test_dataset_versions.py), and the domain rule in `packages/server/tests/unit/ledger/test_findings_domain.py::test_an_analysis_of_an_older_dataset_version_shows_the_newer_one_and_its_time` | written | Backend engineer (Tank) |
| AC-211 | [`e2e/scenarios/test_findings.py::test_a_changed_or_missing_source_fails_the_fact_check`](../../e2e/scenarios/test_findings.py) | written | Backend engineer (Tank) |
| AC-212 | [`e2e/scenarios/test_report_trace.py::test_a_report_by_ana_from_ben_and_anas_findings_traces_each_one_and_bens_approval_lists_his_three`](../../e2e/scenarios/test_report_trace.py): the walk from the report lists the 5 findings, their authors (`wasAttributedTo`) and sources, Ana's own approval is refused, Ben's lists his 3 findings, and the walk up from a cited address reaches the finding and the report (dd3fceaa; the criterion's "down from the report" is the API's `up`) | written | Backend engineer (Tank) |
| AC-214 | [`e2e/scenarios/test_playbook_routing.py::test_the_market_research_playbook_starts_with_its_steps_assigned_by_capability`](../../e2e/scenarios/test_playbook_routing.py) | written | Senior engineer (Neo) |
| AC-218 | [`e2e/scenarios/test_chat_first.py::test_a_chat_agent_does_research_through_mcp_alone`](../../e2e/scenarios/test_chat_first.py) | written | AI engineer (Rama-Kandra) |
| AC-219 | [`e2e/scenarios/test_watcher.py::test_a_save_under_someone_elses_claim_is_recorded_and_warned_within_ten_seconds`](../../e2e/scenarios/test_watcher.py) | written | DevEx engineer (Kid) |
| AC-224 | [`e2e/scenarios/test_registry.py::test_bens_agent_reads_version_1_through_mcp_and_a_publication_naming_it_again_is_refused`](../../e2e/scenarios/test_registry.py) (a result kind; its key is `market_brief`, as the meta-schema's key pattern has no hyphen) | written | Backend engineer (Tank) |
| AC-228 | [`e2e/scenarios/test_journal_reads.py::test_two_replicas_answer_one_journal_list_alike`](../../e2e/scenarios/test_journal_reads.py) | written | Database engineer (Dozer) |
| AC-231 | [`e2e/scenarios/test_journal_reads.py::test_the_state_agrees_with_the_journal_and_a_changed_holder_is_found`](../../e2e/scenarios/test_journal_reads.py) | written | Backend engineer (Tank), Database engineer (Dozer) |
| AC-232 | [`e2e/scenarios/test_past_moments.py::test_lea_reads_anas_claim_as_of_a_moment_it_was_live_and_an_item_made_later_as_not_existing_then`](../../e2e/scenarios/test_past_moments.py) (the criterion's "yesterday 12:00" is a moment of the scenario on the server's clock) | written | Senior engineer (Neo) |
| AC-236 | [`e2e/scenarios/test_replica_crash.py::test_a_replica_killed_before_its_commit_leaves_one_grant_after_the_retry_on_another`](../../e2e/scenarios/test_replica_crash.py) (replica 1's claim transaction waits for the live lock, the last it takes before its commit, which the scenario holds; replica 1 is killed with SIGKILL; once the database ends the orphaned transaction no idempotency key of it remains, and the retry of the same key on the suite's server is granted once, one `claim.granted` entry, and replayed after) | written | Backend engineer (Tank) |
| AC-237 | [`e2e/scenarios/test_crash_resume.py::test_a_step_a_crash_interrupts_is_left_unverified_and_anas_next_session_resumes_it_from_its_checkpoint`](../../e2e/scenarios/test_crash_resume.py) (Ana's Codex session stops calling; its quiet time and its stale time pass by hand on the database's clock, and the server's sweepers expire its claim on `sales.orders` at its lease end, grant Ben's wait and end the session; the step is unverified with its checkpoint kept, her next session's briefing names it, and resuming it makes it running from the last checkpoint `getRun` names; the server side is `packages/server/tests/web/test_runs_playbooks.py::test_a_step_its_ended_session_left_unverified_is_resumed_in_a_new_one` and, for a run without a playbook, `packages/server/tests/web/test_execution_web.py::test_a_step_of_a_run_without_a_playbook_its_ended_session_left_unverified_resumes_from_its_last_checkpoint`) | written | Senior engineer (Neo) |
| AC-253 | [`e2e/scenarios/test_host_restart.py::test_a_host_restarted_40_seconds_after_a_crash_resumes_its_session_its_claim_and_replays_its_buffer`](../../e2e/scenarios/test_host_restart.py) | written | DevEx engineer (Kid), Backend engineer (Tank) |
| AC-258 | [`e2e/scenarios/test_chat_first.py::test_a_researcher_who_works_only_in_claude_gets_a_handed_off_section_in_her_chat`](../../e2e/scenarios/test_chat_first.py); the accept line naming who keeps waiting: `console/projects/baton-ui/src/lib/session-pick/claim-targets.spec.ts` | written | Backend engineer (Tank), Frontend engineer (Trinity) |
| AC-259 | [`e2e/scenarios/test_chat_first.py::test_a_chat_session_adopts_parked_claims_that_are_not_git_paths`](../../e2e/scenarios/test_chat_first.py) | written | Backend engineer (Tank) |
| AC-270 | [`e2e/scenarios/test_chat_first.py::test_a_chat_keeps_a_section_claim_while_its_member_drafts`](../../e2e/scenarios/test_chat_first.py) | written | Database engineer (Dozer) |
| AC-276 | [`e2e/scenarios/test_step_approval.py::test_lea_approves_the_step_she_asked_for_against_bens_peer_review_with_the_changed_source_read_first`](../../e2e/scenarios/test_step_approval.py): the request goes to Lea alone, the step's source_changed mark and her request's `approver_inputs` (wrote none) are read, she answers against Ben's peer review, and the step closes approved; the console's words for them are its unit tests' (`step-approval.spec.ts`, `run-view-model.spec.ts`, `inbox-detail.spec.ts`); the approver's inputs are built in v1 (D862: `packages/server/tests/unit/ledger/test_approver_inputs.py`, `packages/server/tests/integration/test_approver_wrote.py`), and the inbox's "You wrote none of its inputs." line waits for the Frontend engineer's console step | in part | QA engineer (Mouse) |
| AC-281 | [`e2e/scenarios/test_withdrawn_playbook.py::test_a_run_on_a_withdrawn_version_keeps_it_and_new_starts_go_to_the_fixed_version`](../../e2e/scenarios/test_withdrawn_playbook.py), with the run's fixed-by line (`playbook_withdrawn_by`) | written | QA engineer (Mouse) |
| AC-294 | [`e2e/scenarios/test_who_does_what.py::test_replacing_a_responsible_needs_a_reason_is_journaled_and_tells_everyone`](../../e2e/scenarios/test_who_does_what.py) | written | Backend engineer (Tank) |
| AC-298 | [`e2e/scenarios/test_who_does_what.py::test_a_distribution_by_capability_and_load_is_previewed_before_it_applies`](../../e2e/scenarios/test_who_does_what.py), among people; planned: the same among agents of set capacity | written in part | Backend engineer (Tank) |
| AC-302 | [`e2e/scenarios/test_who_does_what.py::test_a_member_asks_to_take_work_and_the_accountable_accepts`](../../e2e/scenarios/test_who_does_what.py) | written | Backend engineer (Tank) |
| AC-309 | [`e2e/scenarios/test_who_does_what.py::test_the_board_shows_a_plans_items_by_state_with_a_lane_per_person`](../../e2e/scenarios/test_who_does_what.py) | written | Backend engineer (Tank), Frontend engineer (Trinity) |
| AC-311 | [`e2e/scenarios/test_who_does_what.py::test_a_wip_limit_warns_and_never_blocks`](../../e2e/scenarios/test_who_does_what.py) | written | Backend engineer (Tank) |
| AC-324 | [`e2e/scenarios/test_who_does_what.py::test_a_lead_adds_a_member_from_the_console_and_her_agent_cannot`](../../e2e/scenarios/test_who_does_what.py); planned: the console's sign-in again after 40 minutes (browser) | written in part | Backend engineer (Tank), Frontend engineer (Trinity) |
| AC-327 | [`e2e/scenarios/test_who_does_what.py::test_the_team_view_shows_each_person_with_availability_and_load_the_reader_may_see`](../../e2e/scenarios/test_who_does_what.py); planned: each row's agents with their surfaces and capabilities | written in part | Backend engineer (Tank) |
| AC-329 | [`e2e/scenarios/test_item_locks.py::test_the_lock_of_a_research_item_with_no_branch_is_renewed_by_the_activities_of_anas_cowork_session`](../../e2e/scenarios/test_item_locks.py): a Cowork session's calls renew the locks of the items it works on (f1b46342); its last check, the lock's `last_renewed_at`, waits for bug B-iiec76jp1klx (D865); the expiry 8 hours after the last renewal is the unit tests' | written, waits | Senior engineer (Neo) |
| AC-340 | [`e2e/scenarios/test_person_confirmation.py::test_a_device_cli_write_lands_once_after_its_person_approves`](../../e2e/scenarios/test_person_confirmation.py) | written | Security engineer (The Keymaker), Backend engineer (Tank) |
| AC-373 | [`e2e/org_sign_in/test_entra_id.py::test_an_admin_turns_entra_id_on_only_after_a_passing_test`](../../e2e/org_sign_in/test_entra_id.py) | written | Security engineer (The Keymaker), Database engineer (Dozer) |
| AC-375 | [`e2e/org_sign_in/test_routing_and_links.py::test_sign_in_follows_the_emails_domain_and_lands_on_the_linked_member`](../../e2e/org_sign_in/test_routing_and_links.py) | written | Security engineer (The Keymaker), Database engineer (Dozer) |
| AC-378 | [`e2e/org_sign_in/test_group_mappings.py::test_mapped_groups_move_a_person_between_teams_and_hand_off_their_open_work`](../../e2e/org_sign_in/test_group_mappings.py), [`e2e/org_sign_in/test_group_mappings.py::test_a_mapping_never_takes_out_a_teams_last_lead`](../../e2e/org_sign_in/test_group_mappings.py) | written | Security engineer (The Keymaker), Database engineer (Dozer) |
| AC-380 | [`e2e/org_sign_in/test_required_sign_in.py::test_requiring_the_provider_keeps_a_break_glass_way_in`](../../e2e/org_sign_in/test_required_sign_in.py) | written | Security engineer (The Keymaker), Database engineer (Dozer) |
| AC-387 | [`e2e/org_sign_in/test_suspension.py::test_requiring_the_provider_moves_no_deadline_suspends_nobody_at_once_and_revives_nobody`](../../e2e/org_sign_in/test_suspension.py) | written | Security engineer (The Keymaker), Database engineer (Dozer) |
| AC-395 | [`e2e/org_sign_in/test_joining.py::test_an_identity_with_a_members_email_joins_nobody_and_is_pointed_to_a_link`](../../e2e/org_sign_in/test_joining.py) | written | Security engineer (The Keymaker), Database engineer (Dozer) |
| AC-479 | [`e2e/scenarios/test_live_replicas.py::test_a_grant_on_one_replica_reaches_a_console_on_another_within_a_second`](../../e2e/scenarios/test_live_replicas.py) | written | Backend engineer (Tank) |
| AC-513 | `console/e2e/project.spec.ts` ("says on the card and in In the way that an item is due after its milestone (R58.6, AC-513)") | written | Frontend engineer (Trinity) |

The same scenarios also prove AC-13 (old token rejected), AC-19 (one member's two sessions conflict) and AC-24
(waiters in arrival order). AC-427 (an approval keeps the inputs its approver wrote as they were, D862) is proved below the end-to-end level by `packages/server/tests/integration/test_approver_wrote.py::test_an_approval_keeps_what_its_approver_wrote_as_it_was_now_and_as_of_its_moment` and `packages/server/tests/unit/ledger/test_approver_inputs.py`. Criteria without `[e2e]` that a scenario proves too: AC-423 (a maintainer ends a run, a contributor's 403 names no person) in `e2e/scenarios/test_run_ends.py`; AC-444, AC-445, AC-447 and AC-449 (whom to ask) in `e2e/scenarios/test_whom_to_ask.py`, played through Claude connectors, whose refusal is the ChatGPT app's; and AC-451 (erasure only after deactivation) in `e2e/scenarios/test_erasure.py`, with the criterion's Lea Park and Ben Okafor in an Acme of its own, where the console fixture's tests play Ada and Ana. The organization sign-in criteria AC-373 to AC-411, at every level, are mapped in
[e2e/org_sign_in/acceptance.md](../../e2e/org_sign_in/acceptance.md).

## Run, session, briefing and import criteria

AC-452 to AC-468 (requirements v36 and v43) carry no `[e2e]`: the slices that built them prove them at the unit and
integration levels, and a scenario where one already plays the rule. `e2e/harness/tests/test_traceability.py` keeps
this table true: one row per criterion, every test named here exists, and every end-to-end test named here carries
the criterion in its `criteria(...)` marker. **Proved**: the tests prove every part. **In part**: the gap says what no
test proves yet. **Planned**: the rule waits for the slice the gap names.

| Criterion | Requirements | Tests | Level | State | Gap |
| --- | --- | --- | --- | --- | --- |
| AC-452 | R54.12 | `packages/server/tests/unit/execution/test_runs_stay_in_their_project.py::test_a_session_starts_no_run_of_another_project_and_stores_nothing`, `packages/server/tests/unit/execution/test_runs_stay_in_their_project.py::test_a_session_starts_no_playbook_run_of_another_project_and_stores_nothing` | unit | proved | |
| AC-453 | R54.12 | `packages/server/tests/unit/execution/test_runs_stay_in_their_project.py::test_the_console_starts_a_run_in_a_project_its_sign_in_is_not_in`, `packages/server/tests/unit/execution/test_runs_stay_in_their_project.py::test_the_console_starts_and_closes_its_persons_step_of_a_run_in_a_project`, `packages/server/tests/unit/execution/test_runs_stay_in_their_project.py::test_the_console_carries_no_run_into_a_session_of_hers_in_another_project`; `e2e/scenarios/test_run_ends.py::test_the_console_moves_a_step_of_a_run_in_another_project_than_a_session_works_in` | unit, e2e | proved | |
| AC-454 | R17.8 | `packages/server/tests/integration/test_delegated_session.py::test_a_delegated_token_claims_in_the_session_it_opened_and_the_journal_names_that_session`, `packages/server/tests/integration/test_delegated_session.py::test_a_delegated_token_naming_its_members_laptop_session_is_refused_and_nothing_is_journaled`, `packages/server/tests/integration/test_delegated_session.py::test_rest_session_writes_refuse_a_delegated_token_naming_the_laptop_session`, `packages/server/tests/integration/test_handoff_accept_named_session.py::test_a_delegated_token_accepting_into_its_members_laptop_session_is_refused_and_the_handoff_stays_offered`, `packages/server/tests/unit/execution/test_session_service.py::test_a_delegated_token_cannot_pull_its_members_live_laptop_run_into_its_own_session`; `e2e/scenarios/test_session_ends.py::test_a_delegated_token_cannot_end_its_members_laptop_session_and_the_console_can` | integration, unit, e2e | proved | |
| AC-455 | R17.8 | `packages/server/tests/unit/execution/test_session_service.py::test_a_service_token_without_a_member_cannot_open_a_session`, `packages/server/tests/mcp/test_surface_contacts.py::test_a_service_token_acting_for_nobody_opens_no_session_at_mcp` | unit, integration | proved | |
| AC-456 | R17.8 | `packages/server/tests/unit/execution/test_session_service.py::test_the_console_still_carries_its_members_orphaned_run_into_her_laptop_session`, `packages/server/tests/unit/execution/test_session_service.py::test_the_console_still_moves_her_live_laptop_run_into_another_session_of_hers` | unit | proved | The first test reads the carry entry's attribution: the person through her console sign-in session, not the session's agent |
| AC-457 | R17.9 | `packages/server/tests/unit/execution/test_session_service.py::test_an_admins_forced_end_is_the_persons_alone`, `packages/server/tests/integration/test_delegated_session.py::test_rest_session_writes_refuse_a_delegated_token_naming_the_laptop_session`, `packages/server/tests/web/test_execution_web.py::test_an_admin_in_the_console_ends_another_members_session_with_a_reason`; `e2e/scenarios/test_session_ends.py::test_an_admins_forced_stop_is_taken_only_from_the_console`, `e2e/scenarios/test_session_ends.py::test_the_person_an_admin_stops_hears_of_it_once_in_the_inbox`, `packages/server/tests/unit/execution/test_admin_stop_notice.py::test_the_person_an_admin_stops_hears_of_it_once_in_her_inbox_with_the_reason` | unit, integration, e2e | proved | |
| AC-458 | R29.11, R51.9 | `packages/server/tests/unit/knowledge/test_knowledge_services.py::test_a_read_of_the_briefing_shows_its_lesson_again_and_neither_marks_nor_journals_it`, `packages/server/tests/web/test_execution_web.py::test_the_briefing_refuses_a_past_moment_rather_than_answer_the_present` | unit | proved | |
| AC-459 | R29.4 | `packages/server/tests/unit/knowledge/test_knowledge_services.py::test_with_eight_other_live_sessions_the_briefing_lists_three_and_counts_the_other_five`, `packages/server/tests/unit/knowledge/test_knowledge_services.py::test_the_briefing_lists_three_live_sessions_and_stays_within_16_kib_on_the_nfr6_shaped_lists` | unit | proved | |
| AC-460 | R32.18 | `packages/devkit-import/tests/test_importer.py::test_a_shared_repository_sends_only_the_audit_trails_the_map_names_and_reports_each_other_one`, `packages/devkit-import/tests/test_importer.py::test_an_import_that_maps_another_members_machine_sends_that_trail`, `packages/devkit-import/tests/test_importer.py::test_the_local_machines_are_devkits_machine_id_and_the_hostnames_it_carried`, `packages/devkit-import/tests/test_importer.py::test_without_a_machine_record_devkit_accepts_no_machine_is_local`; `e2e/contract/devkit/test_import.py::test_an_admin_import_for_a_named_member_sends_that_members_audit_trail` | unit, e2e | proved | |
| AC-461 | R32.19 | `packages/server/tests/integration/test_import_attribution.py::test_audit_records_naming_another_actor_are_their_machines_members_and_make_no_placeholder` | integration | proved | |
| AC-462 | R8.12 | `packages/server/tests/unit/execution/test_execution_domain.py::test_a_session_born_offline_counts_its_outage_from_no_earlier_than_the_buffers_seven_days`, `packages/server/tests/unit/execution/test_execution_domain.py::test_a_session_born_offline_keeps_a_buffered_start_inside_the_buffers_seven_days` | unit | planned | The floor is proved; which edits are reported as found after an outage, and who is told, wait for the Backend engineer's replay outage conflict fix |
| AC-463 | R9.12, NFR-11 | `packages/server/tests/integration/test_data_requests_flow.py::test_an_export_that_fails_five_passes_ends_failed_and_the_member_may_ask_again`, `packages/server/tests/unit/privacy/test_data_request_states.py::test_an_export_ends_failed_at_its_fifth_failed_try_and_is_no_longer_open`, `packages/server/tests/unit/privacy/test_data_request_states.py::test_an_export_whose_fifth_try_died_during_its_read_ends_failed_at_the_next_take` | integration, unit | proved | |
| AC-464 | R46.9 | `console/projects/console/src/app/pages/devices/devices.spec.ts` ("lists the agents of a reader whose computer and connector are revoked under Place not known yet, never as no agent (D616)"), `console/projects/console/src/app/pages/devices/devices-model.spec.ts` ("counts an agent whose device the page does not list under Place not known yet: revoked, inactive or past the read (D616)") | unit | proved | |
| AC-465 | R16.20 | `console/projects/console/src/app/pages/in-use/in-use-model.spec.ts` ("puts what needs the reader first: the claim that lapses first, then the first wait, then the count, now only (D695)"; "says when a stale holder’s claim lapses, except at a past moment"), `console/projects/console/src/app/pages/in-use/in-use.spec.ts` ("answers with the claimed parts in their sources, who waits for what, and the claim that lapses"), `console/e2e/claims-map.spec.ts` ("answers who holds which part and who waits for it, one card per source") | unit, browser | in part | No test reads the page above the fold at 1440 px or whole at 390 px; `dev visual verify VF-iicpwjmz43t7` and VF-iicszgmev6hn checked it once |
| AC-466 | R16.20 | `console/projects/baton-ui/src/lib/claim-bar/claim-model.spec.ts` ("names a document part after its document’s name, never by its address or provider id (D266)"; "names a question, a topic or a deliverable by its kind in words, then its key, as Live does (D266)"), `console/projects/baton-ui/src/lib/claim-pill/claim-pill.spec.ts` ("names each kind of resource the way a person does"), `console/projects/baton-ui/src/lib/claim-bar/claim-bar.spec.ts` ("names a question in plain words in the body face, and keeps the code face for a git path (D266)"), `console/projects/baton-ui/src/lib/session-pick/claim-targets.spec.ts` ("gives documents and questions to the latest Cowork session, and to a coding session when one is live"), `console/projects/live-board/src/app/live-board.spec.ts` ("accepts a handoff into the session picked, then says where the claims went and moves focus"), `console/projects/console/src/app/pages/inbox/inbox-model.spec.ts` ("names a handoff by who sent it and its work, else its parts by their claim labels (AC-466)"), `console/projects/console/src/app/pages/inbox/inbox.spec.ts` ("answers with what ends first and lists waiting items before those for information, each newest first") | unit | proved | |
| AC-467 | R57.15 | `console/projects/console/src/app/pages/my-work/my-work-model.spec.ts` ("names a chat agent labelled only by its product by its app, in the row and the context line (D284)"); the layout: `dev visual verify VF-iicq5sp9jjbs` (verified, VC-iictbzwzhbqd at 1440 px) | unit, visual | in part | No test reads the column template or that Who does it shows whole; only the visual check proves it |
| AC-468 | R16.20 | `console/projects/console/src/app/pages/in-use/in-use-model.spec.ts` ("lists in Needs attention the parts someone waits for and the parts of stale holders, not a live claim nobody waits for (AC-468)"; "leaves out of Needs attention a claim a handoff carries, a parked claim, and at a past moment every stale holder"), `console/projects/console/src/app/pages/in-use/in-use.spec.ts` ("lists in Needs attention Ben’s wait and Cara’s stale claim with when it lapses, not Raj’s live claim (AC-468)"; "says nothing needs attention once nobody waits and every holder’s session is live, and finds nothing there by name"), `console/e2e/claims-map.spec.ts` ("lists in Needs attention the waits and the stale holders, and says so once nothing needs attention (AC-468)") | unit, browser | proved | |

## Criteria for rules that had none

AC-469 to AC-514 (requirements v51, D783) give a criterion to each v1 rule that had none. AC-479 and AC-513 carry
`[e2e]` and are in the acceptance criteria map; the others are proved at the unit and integration levels (D795).
`e2e/harness/tests/test_traceability.py` keeps this table true as it does the previous one. **Proved**, **in part** and
**planned** mean what they mean there; a planned row names the nearest test and what is not built.

| Criterion | Requirements | Tests | Level | State | Gap |
| --- | --- | --- | --- | --- | --- |
| AC-469 | R1.4 | `packages/server/tests/web/test_hooks_web.py::test_a_sub_agents_hook_calls_are_a_lane_of_its_host_session_and_start_no_session` | integration | in part | Live in the console lists sessions only, never their lanes; listing the lane under Ana's session is not built |
| AC-470 | R2.3 | `packages/server/tests/web/test_portfolio.py::test_sources_bind_once_per_prefix_and_unbind`, `packages/server/tests/integration/test_portfolio_repositories.py::test_bindings_of_one_source_never_overlap`, `packages/server/tests/unit/portfolio/test_portfolio_domain.py::test_prefixes_overlap_by_whole_segments` | integration, unit | proved | |
| AC-471 | R3.4, R2.5 | `packages/server/tests/unit/coordination/test_document_addresses.py::test_a_document_named_with_another_case_port_and_fragment_is_the_held_document`, `packages/server/tests/unit/coordination/test_document_addresses.py::test_a_folder_of_documents_conflicts_with_a_document_held_under_it`, `packages/protocol/tests/paths/test_resources.py::test_document_uris_are_normalized` | unit | proved | The folder rule is written twice (`Claim.overlap_with` and `documents_overlap`), so no single change of one breaks the folder conflict; the boundary case catches both |
| AC-472 | R4.3 | `packages/cli/tests/test_background.py::test_the_heartbeat_renews_with_the_session_token_and_reports_activity`, `packages/server/tests/unit/execution/test_execution_domain.py::test_a_heartbeat_pushes_the_lease_and_never_shortens_it`, `packages/server/tests/integration/test_execution_repositories.py::test_a_heartbeat_and_a_lease_extension_never_shorten_the_lease` | unit, integration | in part | No test holds a claim through 15 minutes of heartbeats and reads its token after |
| AC-473 | R5.7 | `packages/server/tests/unit/coordination/test_waits_and_upgrades.py::test_a_sole_shared_holder_is_upgraded_at_once_with_a_new_token`, `packages/server/tests/unit/coordination/test_waits_and_upgrades.py::test_an_upgrade_beside_another_shared_holder_waits_and_is_granted_exclusive_when_it_releases` | unit | proved | |
| AC-474 | R7.3 | `packages/server/tests/unit/coordination/test_waits_and_upgrades.py::test_a_withdrawn_wait_is_released_and_an_unserved_one_expires_after_its_wait_time` | unit | proved | |
| AC-475 | R7.4 | `packages/server/tests/unit/coordination/test_waits_and_upgrades.py::test_the_fifty_first_waiter_is_denied_for_a_full_queue_and_the_fifty_keep_their_places`, `packages/server/tests/web/test_coordination_claims.py::test_the_fifty_first_waiter_is_answered_409_queue_full_and_the_fifty_keep_their_places` | unit | proved | |
| AC-476 | R7.5 | `packages/server/tests/unit/coordination/test_waits_and_upgrades.py::test_a_wait_on_a_pattern_is_granted_once_and_whole_when_every_claim_under_it_ended` | unit | proved | |
| AC-477 | R9.1 | `packages/server/tests/integration/test_claim_journal_atomic.py::test_a_claim_whose_journal_append_fails_leaves_no_claim_and_no_entry_and_a_retry_makes_one_each`, `packages/server/tests/unit/shared/test_command_gateway.py::test_a_refusal_rolls_back_and_its_aftermath_commits_in_a_second_unit` | integration, unit | in part | No test retries the refused write with the same idempotency key |
| AC-478 | R9.2 | `packages/server/tests/unit/journal/test_journal_append_only.py::test_the_contract_has_no_operation_that_changes_or_removes_a_journal_entry`, `packages/server/tests/integration/test_journal_guards.py::test_the_runtime_role_cannot_change_journal_rows` | unit, integration | in part | No test verifies the journal after the refused statements: the fixture's raw entry has a made-up hash |
| AC-480 | R11.7 | `packages/server/tests/mcp/test_claims.py::test_the_baton_session_is_the_handle_and_never_the_protocol_session`, `packages/server/tests/mcp/test_claims.py::test_without_a_session_the_tool_says_to_start_one` | integration | in part | With one live session, the omitted handle resolves to it (contracts/mcp.md, D613), so the criterion's bare call claims; the test opens a second session, where the protocol session alone resolves nothing |
| AC-481 | R12.5 | `packages/server/tests/web/test_hooks_web.py::test_a_full_briefing_keeps_the_session_handle_and_the_check_line_whole`, `packages/cli/tests/test_install.py::test_claude_code_hooks_are_written_in_exec_form_with_the_absolute_launcher`, `packages/cli/tests/hook/test_host_fixtures.py::test_each_recorded_payload_parses_to_its_expected_event`, `packages/cli/tests/hook/test_git_hook.py::test_a_foreign_exclusive_claim_stops_the_commit_in_enforce`, `packages/server/tests/unit/integration/test_hook_service.py::test_a_pre_commit_check_denies_paths_others_hold_in_enforce` | integration, unit | proved | |
| AC-482 | R12.6, R20.3 | `packages/cli/tests/hook/test_host_fixtures.py::test_each_recorded_payload_parses_to_its_expected_event`, `packages/cli/tests/hook/test_host_fixtures.py::test_each_answer_renders_to_its_recorded_stdout`, `packages/cli/tests/hook/test_entry.py::test_an_unknown_host_shape_is_reported_once_with_its_keys_then_left_alone`, `packages/server/tests/unit/integration/test_hook_service.py::test_an_unknown_host_reports_its_key_names_never_their_values` | unit | proved | |
| AC-483 | R12.7 | `packages/cli/tests/hook/test_start_time.py::test_a_hook_gives_up_on_a_silent_server_within_its_budget_from_process_start`, `packages/cli/tests/hook/test_start_time.py::test_a_hook_whose_server_answers_in_100_ms_ends_within_200_ms_more` | integration | proved | Both bounds are counted in starts of the machine's own Python, as the other start-time tests are |
| AC-484 | R13.2 | `packages/cli/tests/hook/test_git_hook.py::test_pre_push_checks_the_paths_of_every_commit_the_remote_lacks` | integration | proved | |
| AC-485 | R13.5 | `packages/server/tests/unit/integration/test_hook_service.py::test_a_pre_commit_check_tells_the_session_its_claim_was_broken_and_when` | unit | in part | The answer's `lost` carries the claim, `broken` and 10:00; its text line names the claim id only, not the path or when it was broken |
| AC-486 | R14.3 | `packages/sdk/tests/test_operations_match_the_contract.py::test_every_operation_of_the_contract_has_a_client_method`, `packages/sdk/tests/test_operations_match_the_contract.py::test_the_committed_operations_are_what_the_contract_generates`, `packages/sdk/tests/test_strict_typing.py::test_pyright_checks_the_sdk_source_in_strict_mode` | unit | in part | No test runs pyright strict on the SDK; CI's lint job runs it |
| AC-487 | R15.1 | `packages/server/tests/web/test_contract.py::test_every_route_is_an_operation_of_the_contract`, `packages/server/tests/web/test_contract.py::test_every_route_carries_the_authorization_of_its_operation` | unit | proved | |
| AC-488 | R17.2 | `packages/server/tests/unit/identity/test_token_lifetimes.py::test_a_session_token_is_refused_past_twelve_hours_after_its_issue`, `packages/server/tests/unit/identity/test_token_lifetimes.py::test_a_device_tokens_end_moves_to_ninety_days_after_the_use_that_rotates_it`, `packages/server/tests/unit/identity/test_token_lifetimes.py::test_a_service_account_token_of_365_days_ends_365_days_after_its_issue`, `packages/server/tests/unit/identity/test_token_lifetimes.py::test_a_service_account_token_of_400_days_is_refused_at_its_field`, `packages/cli/tests/hook/test_rotation.py::test_a_token_rotated_within_the_day_is_used_as_it_is` | unit | proved | `DEVICE_SLIDING` is not what rotation reads: the successor's 90 days come from the device kind's lifetime |
| AC-489 | R21.4 | `packages/server/tests/integration/test_note_generated.py::test_the_generated_part_shows_the_records_never_the_writers_text_and_counts_a_done_task_out` | integration | proved | |
| AC-490 | R22.3 | `packages/server/tests/integration/test_initiative_progress.py::test_a_projects_item_linked_with_a_reason_counts_toward_its_initiative` | integration | proved | `updateItem` links an item to an initiative and refuses it without a reason (R23.3); the initiative's progress counts every item linked to it |
| AC-491 | R23.1 | `packages/server/tests/unit/work/test_item_rules.py::test_a_title_has_1_to_200_characters_and_an_id_is_never_given_again` | unit | proved | |
| AC-492 | R24.4 | `packages/server/tests/unit/work/test_item_rules.py::test_a_locked_item_refuses_a_change_naming_its_holder_and_takes_comments_links_and_watchers` | unit | proved | |
| AC-493 | R25.3 | `packages/server/tests/unit/work/test_item_rules.py::test_an_item_shows_its_estimate_and_the_minutes_spent_on_it` | unit | proved | The minutes are the ledger's sum of the item's activities |
| AC-494 | R26.1 | `packages/server/tests/unit/work/test_plan_services.py::test_each_plan_kind_has_its_template_sections`, `packages/server/tests/unit/work/test_plans.py::test_each_kind_starts_with_the_sections_the_contract_lists_and_a_doc_with_none`, `packages/server/tests/unit/work/test_plan_services.py::test_a_given_empty_body_is_kept_and_a_left_out_one_is_hashed_as_its_template`, `packages/server/tests/web/test_work.py::test_a_plan_sent_without_a_body_starts_with_its_kinds_template_sections`, `packages/server/tests/unit/work/test_plans.py::test_a_plan_belongs_to_exactly_one_project_or_one_initiative`, `packages/server/tests/unit/work/test_plans.py::test_a_doc_has_no_state_and_no_anchors` | unit, web | proved | |
| AC-495 | R26.6 | `packages/server/tests/unit/work/test_plan_services.py::test_a_body_hash_from_devkit_that_differs_is_recorded_as_drift`, `packages/server/tests/unit/work/test_plans.py::test_a_body_hash_check_reports_drift` | unit | proved | |
| AC-496 | R27.5 | `packages/server/tests/unit/execution/test_session_log_by_hand.py::test_a_line_written_by_hand_names_the_member_her_device_and_the_direct_agent`, `packages/cli/tests/test_knowledge_commands.py::test_a_session_line_written_by_hand_names_the_project_and_the_branch_when_it_is_code` | unit | proved | |
| AC-497 | R28.6 | `packages/server/tests/unit/execution/test_lane_records.py::test_a_lane_records_its_sub_agent_step_scope_start_end_and_outcome` | unit | proved | |
| AC-498 | R28.8 | `packages/server/tests/unit/execution/test_run_service.py::test_a_message_is_listed_until_its_receiver_acknowledges_it` | unit | proved | |
| AC-499 | R29.1 | `packages/server/tests/web/test_knowledge.py::test_a_lesson_on_files_and_commands_is_stored_open_and_one_anchored_on_a_dataset_is_refused` | unit | proved | |
| AC-500 | R29.5 | `packages/server/tests/unit/knowledge/test_briefing_decisions.py::test_the_briefing_asks_for_the_decisions_of_the_last_seven_days_and_lists_them`, `packages/server/tests/unit/execution/test_recent_decisions.py::test_the_decisions_taken_in_the_seven_days_before_a_session_starts_are_listed_and_older_ones_not` | unit | proved | Execution reads the 200 newest taken decisions before it filters |
| AC-501 | R31.5 | `packages/cli/tests/test_knowledge_commands.py::test_the_standup_lists_each_persons_closed_started_and_session_lines` | unit | in part | The console has no standup view (not built); no test reads the standup's `--json` and `--markdown` forms |
| AC-502 | R32.4 | `packages/devkit-import/tests/test_item_states.py::test_a_devkit_item_state_imports_as_batons` | unit | proved | |
| AC-503 | R32.10 | [`e2e/contract/devkit/test_import.py::test_a_token_in_a_note_is_named_by_the_report_and_held_by_no_stored_text_export_or_journal_entry`](../../e2e/contract/devkit/test_import.py), `packages/server/tests/unit/devkit/test_import_service.py::test_the_server_redacts_a_secret_the_importer_missed_and_counts_both`, `packages/server/tests/unit/devkit/test_import_service.py::test_an_audit_record_names_no_secret_and_counts_none`, `packages/server/tests/unit/devkit/test_import_service.py::test_the_report_keeps_the_first_2000_secrets_in_order_across_batches`, `packages/cli/tests/test_import_command.py::test_the_report_names_the_note_and_the_kind_of_each_secret_and_where_it_was_redacted`, `packages/devkit-import/tests/test_secrets.py::test_a_seeded_secret_in_an_item_never_leaves_the_machine`, `packages/devkit-import/tests/test_secrets.py::test_a_secret_in_a_changelog_reason_is_redacted` | unit, e2e | proved | |
| AC-504 | R34.4 | `packages/server/tests/unit/ledger/test_ledger_services.py::test_a_walk_from_a_node_the_reader_cannot_see_is_not_found`, `packages/server/tests/integration/test_ledger_repositories.py::test_the_walk_follows_each_edge_once_at_its_least_depth_within_hops_and_visible_projects` | unit, integration | in part | No test pages a 5-hop walk or compares the API, MCP, and console answers |
| AC-505 | R35.8 | `packages/server/tests/unit/handoffs/test_handoff_states.py::test_dismissing_takes_it_out_of_the_briefing_which_otherwise_shows_it_for_seven_days` | unit | proved | |
| AC-506 | R35.11 | `packages/server/tests/integration/test_handoff_carry_refusals.py::test_a_handoff_carrying_anothers_claim_or_one_already_carried_is_refused_and_the_pending_one_is_kept` (D699: Ben's claim answers 404 exactly as an unknown id does, so the refusal names no claim of another session; the carried claim answers 409 carried-elsewhere) | integration | proved | |
| AC-507 | R36.3 | `packages/server/tests/unit/ledger/test_ledger_services.py::test_estimates_show_a_ratio_over_three_people_and_none_over_fewer`, `packages/server/tests/unit/ledger/test_ledger_domain.py::test_a_figure_over_fewer_than_three_people_shows_others_no_number_and_each_person_their_share` | unit | in part | No test reads a run's and an item's ratio (1.2) |
| AC-508 | R43.6 | `packages/server/tests/unit/coordination/test_document_addresses.py::test_sections_overlap_by_their_heading_paths_only` | unit | proved | The claim service has no port that reads a document's content |
| AC-509 | R50.4 | `packages/protocol/tests/canonical/test_canonical.py::test_keys_are_sorted_and_separators_are_compact`, `packages/server/tests/unit/shared/test_person_confirmation_gate.py::test_the_body_digest_is_of_the_rfc_8785_form_and_a_body_baton_cannot_bind_has_none` | unit | in part | Key order is proved; `1.0` and `1` do not hash alike: the request body digest re-encodes `1.0` as `1.0`, and the canonical form refuses floats |
| AC-510 | R52.1 | `packages/server/tests/unit/integration/test_live_shutdown.py::test_the_listen_connection_fails_readiness_only_after_five_seconds_down`, `packages/server/tests/unit/shared/test_health.py::test_readiness_is_up_until_the_context_closes` | unit | in part | No test stops PostgreSQL under two replicas and reads both readiness checks |
| AC-511 | R54.10 | `packages/server/tests/integration/test_plans_teams_backfill.py::test_watchers_become_informed_people_with_the_watchers_version` | integration | in part | No test reads the upgraded item's responsible from its assignee, or the step's |
| AC-512 | R57.12, NFR-17 | `packages/server/tests/integration/test_board_performance.py::test_a_board_of_1000_open_cards_shows_50_per_column_and_more_of_ready_only_when_asked`, `packages/server/tests/integration/test_board_performance.py::test_at_least_95_of_100_openings_of_the_1000_card_board_answer_in_under_1_second`, `packages/server/tests/web/test_board_requester.py::test_a_board_page_counts_its_open_take_requests_in_one_read_whatever_its_size` | integration | proved | The 1-second bound is timed only with `BATON_PERF=1` on a quiet machine, as the claims' budgets are |
| AC-514 | R58.10 | `console/projects/console/src/app/pages/project/tabs.spec.ts` ("shows a complete bind command for each kind of place, with the kind the CLI requires and an address it accepts") | unit | in part | No test reads the policy with its editor, `baton project set --priority`, or that the CLI has no policy command |

## Decision deadline and import map criteria

AC-515 to AC-521 (requirements v56, D867) cover a decision's deadline, which is shown and never enforced, and an
open import's identity map (`updateImport`). None carries `[e2e]`: the requirements name the server tests that prove
each (D867), and `e2e/harness/tests/test_traceability.py` keeps this table true as it does the two before it.

| Criterion | Requirements | Tests | Level | State | Gap |
| --- | --- | --- | --- | --- | --- |
| AC-515 | R28.15 | `packages/server/tests/web/test_execution_web.py::test_a_decision_answers_the_deadline_it_was_asked_with_and_refuses_one_already_past`, `packages/server/tests/unit/execution/test_execution_domain.py::test_a_decision_keeps_the_deadline_it_was_asked_with_and_journals_it`, `packages/server/tests/integration/test_execution_repositories.py::test_a_decision_reads_back_with_the_deadline_it_was_asked_with` | unit, integration | proved | |
| AC-516 | R28.15 | `packages/server/tests/unit/execution/test_execution_domain.py::test_a_decision_deadline_is_after_now_and_within_366_days` | unit | proved | |
| AC-517 | R32.20 | `packages/server/tests/unit/devkit/test_import_service.py::test_an_open_import_takes_a_new_map_whole_and_journals_its_digest_and_counts`, `packages/server/tests/unit/devkit/test_import_web.py::test_an_open_import_changes_its_map_at_the_version_it_read_and_answers_its_etag` | unit | proved | |
| AC-518 | R32.20 | `packages/server/tests/unit/devkit/test_import_service.py::test_a_resumed_import_maps_the_machine_found_since_and_imports_its_trail`, `packages/server/tests/unit/devkit/test_import_service.py::test_a_batch_after_the_change_imports_the_trail_of_the_machine_the_new_map_names` | unit | proved | |
| AC-519 | R32.20 | `packages/server/tests/unit/devkit/test_import_service.py::test_an_identity_whose_records_the_import_applied_keeps_its_member` | unit | proved | |
| AC-520 | R32.20 | `packages/server/tests/unit/devkit/test_import_service.py::test_its_starter_or_an_admin_with_a_recent_sign_in_changes_the_map_under_create_imports_rules`, `packages/server/tests/unit/devkit/test_import_web.py::test_another_member_cannot_see_or_change_an_import_s_map` | unit | proved | |
| AC-521 | R32.20 | `packages/server/tests/unit/devkit/test_import_service.py::test_a_change_names_the_version_it_read`, `packages/server/tests/unit/devkit/test_import_service.py::test_an_ended_import_keeps_its_map` | unit | proved | |

## Other v1 criteria

Every other v1 criterion without `[e2e]`, as the open criteria are proved (D903): one row each, in id order. A test
that proves its criterion whole names the id at the start of its docstring or in a comment above a console spec, and
`e2e/harness/v1_criteria.txt` marks it named; `e2e/harness/tests/test_traceability.py` checks that each row's
criterion is in no other map, that every test a row names exists and names the id, and that a proved row's criterion
is marked named. **Proved**: the tests prove every part. **Release check**: the criterion is met by a release or
process step, named in the gap, not by a test.

| Criterion | Requirements | Tests | Level | State | Gap |
| --- | --- | --- | --- | --- | --- |
| AC-2 | R1.2 | `packages/server/tests/integration/test_console_claim_release.py::test_a_release_from_the_console_is_attributed_to_the_member_directly_from_the_web_console` | integration | proved | |
| AC-7 | R2.6 | `packages/server/tests/web/test_work.py::test_a_backlog_item_moved_to_done_is_refused_with_its_allowed_moves_and_stays_in_backlog` | web | proved | |
| AC-9 | R3.2, R3.3 | `packages/protocol/tests/paths/test_overlap.py::test_a_check_of_another_spelling_meets_the_claim_on_the_same_file` | unit | proved | |
| AC-10 | R3.6 | `packages/server/tests/web/test_coordination_claims.py::test_a_claim_made_without_a_branch_scope_covers_every_branch_for_others_and_for_its_own_session` | web | proved | |
| AC-11 | R4.1, R4.2 | `packages/server/tests/web/test_hook_claims_over_time.py::test_heartbeats_every_thirty_seconds_for_two_hours_keep_the_claim_and_its_token` | web | proved | |
| AC-17 | R5.1, R7.1 | `packages/server/tests/unit/coordination/test_claim_service.py::test_a_directory_claim_waits_first_behind_a_shared_file_claim_and_is_granted_at_its_release` | unit | proved | |
| AC-20 | R5.8 | `packages/server/tests/unit/coordination/test_claim_service.py::test_a_second_intent_claim_on_one_file_is_granted_and_its_answer_lists_the_first`; `e2e/scenarios/test_contention.py::test_a_renewed_intent_claim_lists_the_other_intent_holder_too` (Ana's renewed answer lists Ben's claim) | unit, e2e | proved | |
| AC-21 | R5.4, R8.9 | `packages/protocol/tests/paths/test_patterns.py::test_invalid_patterns_are_refused_with_the_reason`, `packages/server/tests/web/test_coordination_claims.py::test_a_brace_pattern_is_refused_with_the_allowed_syntax_and_a_contributors_root_claim_with_403` | unit, web | proved | |
| AC-23 | R6.3 | `packages/server/tests/web/test_coordination_claims.py::test_another_persons_reason_reaches_the_agent_framed_with_its_author_and_without_its_control_character` | web | proved | |
| AC-25 | R7.1 | `packages/server/tests/unit/coordination/test_scope_decisions.py::test_a_shared_request_waits_behind_an_earlier_exclusive_waiter_and_is_served_after_it` | unit | proved | |
| AC-27 | R35.5 | `packages/server/tests/unit/handoffs/test_handoff_service.py::test_a_handoff_to_an_offline_member_waits_overnight_and_his_acceptance_takes_its_claim_and_item`, `packages/server/tests/unit/knowledge/test_knowledge_services.py::test_the_briefing_frames_hostile_text_in_every_list_and_stays_within_its_budget`, `packages/server/tests/unit/work/test_work_services.py::test_an_accepted_handoff_gives_its_items_to_the_receiver_unless_reassigned_meanwhile` | unit | proved | |
| AC-32 | R8.2 | `packages/server/tests/unit/portfolio/test_portfolio_services.py::test_a_lease_time_change_makes_a_journaled_version_and_one_out_of_range_is_refused` | unit | proved | |
| AC-34 | R8.3 | `packages/server/tests/web/test_hook_claims_over_time.py::test_advise_lets_a_conflicting_edit_through_with_a_warning_and_an_intent_claim` | web | proved | |
| AC-35 | R8.6 | `packages/server/tests/unit/coordination/test_claim_service.py::test_under_a_whole_repository_claim_a_lockfile_edit_meets_no_claim_and_its_exact_claim_is_granted` | unit | proved | |
| AC-36 | R8.7 | `packages/server/tests/web/test_hook_claims_over_time.py::test_two_agents_editing_a_shared_by_default_file_both_proceed_with_shared_claims` | web | proved | |
| AC-38 | R8.10 | `packages/cli/tests/hook/test_entry.py::test_fail_closed_pauses_a_covered_edit_within_the_budget_and_lets_an_exempt_one_through`, `packages/cli/tests/hook/test_outage.py::test_fail_closed_allows_exempt_paths`, `packages/cli/tests/hook/test_outage.py::test_fail_closed_denies_edits_of_paths_that_need_claims` | unit | proved | |
| AC-39 | R8.8 | `packages/cli/tests/hook/test_git.py::test_ignored_paths_are_the_ones_git_ignores`, `packages/server/tests/web/test_hooks_web.py::test_the_clis_pre_edit_hook_sends_nothing_for_paths_git_ignores_and_nothing_is_claimed` | unit, web | proved | |
| AC-45 | R9.10, R9.8 | `packages/server/tests/integration/test_erasure_keeps_journal_verifiable.py::test_an_erased_members_journals_show_pseudonyms_and_still_verify`, `packages/server/tests/unit/identity/test_erasure.py::test_erasure_pseudonymizes_the_member_and_their_devices_and_deletes_their_personal_rows`, `packages/server/tests/unit/journal/test_journal.py::test_erasure_keeps_the_chain_verifying` | integration, unit | proved | |
| AC-46 | R13.4 | `packages/server/tests/unit/integration/test_commit_session_resolution.py::test_an_unnamed_commit_with_two_live_sessions_is_recorded_as_ambiguous_with_both_candidates`, `packages/server/tests/unit/integration/test_commit_session_resolution.py::test_the_candidates_are_the_twenty_sessions_started_last_oldest_first`, `packages/server/tests/unit/integration/test_commit_session_resolution.py::test_a_session_of_the_member_on_another_repository_is_no_candidate`, `packages/server/tests/unit/ledger/test_ambiguous_commit_result.py::test_an_ambiguous_commit_is_recorded_unattributed_with_its_candidates`, `packages/server/tests/unit/ledger/test_ledger_domain.py::test_an_ambiguous_commits_candidates_are_stored_as_ids_and_answered_as_session_ids` | unit | proved | |
| AC-47 | R9.7 | `packages/sdk/tests/integrations/test_claude_agent_sdk.py::test_the_contents_an_agent_writes_never_reach_baton`, `packages/server/tests/integration/test_journal_holds_no_content.py::test_an_edit_and_a_test_run_leave_no_content_and_no_command_line_anywhere` | integration, unit | proved | |
| AC-49 | R9.9 | `packages/server/tests/integration/test_journal_retention_run.py::test_retention_removes_the_entries_past_13_months_keeps_the_rest_and_the_chain_still_verifies` | integration | proved | |
| AC-52 | R11.1, R11.2 | `packages/server/tests/mcp/test_resource_cache_hints.py::test_a_client_finds_every_tool_and_the_briefing_resource_whose_read_carries_its_cache_hint`, `packages/server/tests/mcp/test_resource_cache_hints.py::test_the_note_policy_and_board_reads_carry_their_own_cache_hints` | integration | proved | |
| AC-55 | R15.4 | `packages/server/tests/web/test_coordination_claims.py::test_a_retried_claim_with_its_key_changes_nothing_and_the_key_with_another_path_is_refused`, `packages/server/tests/integration/test_idempotency_and_live.py::test_a_key_reused_with_another_body_or_route_is_refused` | web, integration | proved | |
| AC-57 | R12.3, R12.4 | `packages/cli/tests/hook/test_entry.py::test_a_read_sends_nothing_and_the_edit_after_it_sends_only_its_metadata`, `packages/cli/tests/hook/test_entry.py::test_the_post_tool_record_carries_the_git_blob_hash_and_never_ignored_paths`, `packages/sdk/tests/integrations/test_claude_agent_sdk.py::test_reads_and_shell_commands_send_nothing`, `packages/server/tests/unit/integration/test_hook_service.py::test_an_edit_is_journaled_with_its_tool_path_hash_outcome_and_duration_only` | integration, unit | proved | |
| AC-59 | R13.8 | `packages/cli/tests/test_install.py::test_a_rebase_onto_a_main_that_changed_300_files_sends_none_of_them_to_baton` | unit | proved | |
| AC-60 | R5.6, NFR-1 | `packages/cli/tests/hook/test_git_hook.py::test_a_push_of_a_hundred_thousand_paths_is_checked_in_batches_of_ten_thousand_within_fifteen_seconds`, `packages/cli/tests/hook/test_git_hook.py::test_a_very_large_push_is_sent_in_batches` | unit | release check | The server's answer to one 10,000-path check within its share of the 15 seconds is measured for NFR-1 before the release; the tests prove the hook's batches and bound on the loopback |
| AC-63 | R17.4 | `packages/server/tests/integration/test_compromised_session_token.py::test_a_session_token_reported_compromised_fails_ends_its_session_and_is_annotated` | integration | proved | |
| AC-70 | R21.2, R21.3 | `packages/server/tests/web/test_portfolio.py::test_two_sections_saved_from_version_7_both_succeed_and_a_later_save_from_7_gets_the_current_text` | web | proved | |
| AC-71 | R15.2 | `packages/server/tests/web/test_coordination_claims.py::test_a_claim_with_an_invalid_pattern_answers_422_as_problem_details` | web | proved | |
| AC-72 | R15.3 | `packages/server/tests/integration/test_journal_pages.py::test_a_query_that_1234_entries_match_reads_in_25_pages_of_50_with_each_entry_once` | integration | proved | |
| AC-73 | R16.1, R27.3, R31.1 | `console/e2e/board.spec.ts` ("shows a live coding session’s person, agent, device, project, branch, step, status block and claims") | console e2e | proved | |
| AC-74 | R16.2, R5.5 | `console/projects/console/src/app/pages/in-use/in-use.spec.ts` ("lists each part in use as one flat row, file › part, with its holders as pills and its last change"), `packages/server/tests/web/test_coordination_claims_map.py::test_twelve_claims_and_300_journaled_paths_make_the_whole_tree_with_each_claims_holder_mode_lease_and_queue` | console, web | proved | |
| AC-75 | R16.5, NFR-12 | `console/e2e/claims-map.spec.ts` ("breaks a claim by keyboard alone, each control named with a visible focus, and People, In use and the dialog pass axe") | console e2e | proved | |
| AC-77 | R17.3 | `e2e/scenarios/test_token_storage.py::test_no_column_of_the_database_holds_a_device_or_session_tokens_secret` | e2e | proved | |
| AC-78 | R17.5 | `packages/server/tests/unit/portfolio/test_portfolio_services.py::test_a_contributor_cannot_change_the_policy` | unit | proved | |
| AC-79 | R17.5 | `packages/server/tests/mcp/test_viewers.py::test_a_viewers_agent_is_refused_a_claim_with_403` | mcp | proved | |
| AC-80 | R33.6 | `packages/server/tests/unit/ledger/test_ledger_services.py::test_neither_the_producers_other_agent_session_nor_the_producer_approves_and_another_member_does` | unit | proved | |
| AC-86 | R21.1 | `packages/server/tests/web/test_portfolio.py::test_the_registry_reads_back_devkits_fields_and_journals_each_change_with_its_reason` | web | proved | |
| AC-87 | R21.5 | `packages/server/tests/unit/coordination/test_archived_project_named.py::test_a_claim_on_a_path_of_archived_legacy_is_refused_with_legacy_is_archived` | unit | proved | |
| AC-89 | R23.3, R23.2 | `packages/server/tests/web/test_work.py::test_a_move_to_later_needs_a_reason_and_its_changelog_line_names_the_version_time_chain_and_reason` | web | proved | |
| AC-93 | R24.2, R24.3 | `packages/server/tests/unit/coordination/test_lock_renewal.py::test_a_branch_lock_whose_only_session_left_the_branch_expires_eight_hours_after_its_last_renewal`, `packages/server/tests/unit/work/test_work_services.py::test_an_expired_lock_returns_the_item_to_ready_as_a_system_entry` | unit | proved | |
| AC-94 | R24.5 | `packages/server/tests/unit/work/test_delegate_reason.py::test_a_delegated_item_reaches_the_teammates_inbox_with_its_reason` | unit | proved | |
| AC-95 | R24.6 | `packages/server/tests/unit/work/test_work_services.py::test_reconcile_lists_four_stale_items_and_applying_it_fixes_the_lockless_and_the_merged_one_only` | unit | proved | |
| AC-97 | R25.1 | `packages/server/tests/unit/work/test_work_services.py::test_a_dependency_back_onto_its_blocker_is_refused_naming_both_items` | unit | proved | |
| AC-98 | R25.2 | `packages/server/tests/unit/work/test_work_services.py::test_a_parent_with_an_open_child_is_refused_done_without_a_reason_naming_the_child` | unit | proved | |
| AC-101 | R26.4, R26.2, R26.3 | `packages/server/tests/unit/work/test_plan_services.py::test_a_changed_approved_plan_goes_back_to_draft_and_its_revision_names_the_approval` | unit | in part | The changelog line's words: the console says "the approval of version N no longer holds", and approvePlan moving the plan to the next version makes the criterion's "approved at version 3 … covered v3" impossible as worded: B-iielzyb6fby8 |
| AC-149 | R25.7 | `packages/server/tests/unit/work/test_comment_search.py::test_a_comment_is_found_by_a_reader_of_its_project_and_by_nobody_else` | unit | in part | The hit answers the comment's own `cmt_` ref, which the console's palette cannot open, so it drops the hit: no link to T-1 |
| AC-150 | R26.7 | `packages/server/tests/unit/work/test_plans.py::test_an_initiative_doc_takes_a_revision_with_its_hash_but_no_approval_and_no_anchor` | unit | in part | The refused approval says "plan in state doc cannot approve.", not "a doc has no approval"; no test reads the changelog line or the refused link to `R1` |
| AC-152 | R29.7 | `packages/server/tests/web/test_knowledge.py::test_a_merge_through_the_api_keeps_both_occurrences_and_journals_each_change_with_its_reason` | web | proved | |
| AC-153 | R30.1 | `packages/server/tests/integration/test_portfolio_as_of.py::test_a_revised_delivery_policy_keeps_version_1_readable_and_refuses_a_body_that_is_not_json` | integration | proved | |
| AC-154 | R32.11 | `packages/server/tests/unit/devkit/test_import_service.py::test_imported_history_survives_the_first_retention_run_and_the_report_counted_it` | unit | proved | |
| AC-156 | R33.8 | `packages/server/tests/unit/ledger/test_ledger_services.py::test_a_one_member_organization_labels_its_own_approval` | unit | in part | The trace's approval node is labeled with its verdict, not "self-approved (one-member organization)"; no service test refuses the producing session's approval in a one-member organization |
| AC-168 | R38.12 | `packages/server/tests/mcp/test_surface_criteria.py::test_a_host_without_mcp_apps_gets_the_board_as_text_with_five_sessions_and_the_rest_counted` | integration | proved | |
| AC-169 | R38.13 | `packages/server/tests/mcp/test_surface_criteria.py::test_the_chatgpt_app_off_by_default_is_refused_while_claude_connectors_on_answer` | integration | proved | |
| AC-170 | R38.14 | `packages/server/tests/mcp/test_surface_criteria.py::test_a_holders_reason_in_markup_reaches_the_agent_as_quoted_text_naming_the_holder`; `console/projects/live-board/src/app/live-board.spec.ts` ("renders other people’s text as text, never as markup"); `console/e2e/live-board.spec.ts` ("shows other people’s text as text") | integration, unit, e2e | proved | |
| AC-175 | R39.4 | `packages/cli/tests/hook/test_git.py::test_the_same_three_lines_hash_alike_in_a_crlf_checkout_and_an_lf_one` | unit | proved | CI runs it on Linux, macOS and Windows |
| AC-176 | R39.5, R14.5 | `packages/cli/tests/test_credentials.py::test_the_native_reader_finds_what_keyring_wrote_in_the_os_store` | unit | in part | Runs on the macOS and Windows CI runners only; nothing runs `baton login` against a Linux Secret Service or checks that no file under the home folder holds the token |
| AC-177 | R39.5 | `packages/cli/tests/hook/test_kernel_keyring.py::test_a_secret_lives_in_the_persistent_keyring_with_its_permissions_and_expiry` | unit | in part | Nothing checks that no file holds the token, or that a headless Linux machine asks to sign in again after a reboot |
| AC-179 | R39.7, R20.5, R39.1 | | CI | release check | `ci.yml`'s `unit suites` job runs the client suites on `ubuntu-latest`, `windows-latest` and `macos-latest` with `fail-fast: false`; its `ci passed` job fails when any leg fails, and the ruleset `main: pull request and ci passed` requires that check before a pull request merges |
| AC-182 | R16.7 | `packages/server/tests/unit/identity/test_connectors.py::test_a_connector_token_is_announced_on_the_day_a_week_before_its_end_and_refused_after_it`, `packages/server/tests/unit/inbox/test_inbox_services.py::test_a_connector_token_ending_in_seven_days_lands_in_its_members_inbox`; `console/projects/console/src/app/pages/devices/devices.spec.ts` ("warns of a connector token a week before its end and says it ended after it") | unit | proved | |
| AC-183 | R16.7 | `packages/server/tests/mcp/test_surface_criteria.py::test_a_connector_token_never_carries_admin_and_stops_answering_when_its_surface_is_switched_off` | integration | proved | |
| AC-185 | R16.8, R29.10 | `packages/server/tests/unit/knowledge/test_lessons_asks.py::test_a_filtered_set_is_confirmed_with_its_count_the_rest_still_ask_and_an_auditor_cannot_confirm`; `console/projects/console/src/app/pages/lessons/lessons.spec.ts` ("confirms a filtered set with the count the server had, and recounts when lessons arrive") | unit | proved | |
| AC-191 | R35.12 | `console/projects/baton-ui/src/lib/session-pick/session-pick.spec.ts` ("preselects the latest coding session, lists the other coding session, then the chat with its lapse, and names the waiter") | unit | proved | |
| AC-192 | R35.12 | `packages/server/tests/integration/test_handoff_accept_named_session.py::test_an_accept_naming_another_persons_an_ended_or_another_projects_session_changes_nothing` | integration | proved | |
| AC-199 | R41.1, R41.4 | `packages/server/tests/web/test_work.py::test_an_item_of_an_organizations_type_is_refused_without_its_required_field_and_takes_its_prefix` | unit | proved | |
| AC-200 | R41.5 | `packages/server/tests/web/test_work.py::test_a_new_template_version_leaves_an_item_on_its_own_and_binds_only_new_items` | unit | proved | |
| AC-204 | R42.2 | `packages/cli/tests/watch/test_commands.py::test_one_folder_mapped_at_two_local_paths_asks_about_one_source_and_names_anas_claim` (two local paths ask about one source path) and `packages/server/tests/unit/coordination/test_claim_service.py::test_a_check_of_a_path_in_a_folder_source_names_the_claim_another_person_holds_on_it` (the check names Ana's claim) | unit | proved | |
| AC-205 | R42.5 | `packages/server/tests/web/test_portfolio.py::test_a_dataset_address_with_a_password_is_refused_and_no_source_answer_entry_or_log_line_holds_it` | unit | proved | |
| AC-210 | R44.1, R44.2 | `packages/server/tests/unit/ledger/test_findings_services.py::test_a_finding_needs_a_citation_and_the_journal_keeps_only_the_passages_hash` (D920: the passage is erasable text and never journaled, as R44.1 and D89 say; none is stored when the organization keeps hashes only) | unit | proved | |
| AC-213 | R44.1 | `packages/server/tests/web/test_ledger.py::test_an_analysis_keeps_its_notebook_as_a_uri_and_a_hash_and_one_sending_its_text_is_refused` | unit | proved | |
| AC-216 | R49.2 | `packages/server/tests/integration/test_run_withdrawn_playbook.py::test_a_new_version_leaves_a_running_run_on_its_own_and_the_next_run_follows_it` | integration | proved | |
| AC-222 | R47.5 | `packages/cli/tests/watch/test_observe.py::test_words_lock_file_is_not_recorded_and_a_conflicted_copy_is_a_new_file_the_originals_claim_misses` | unit | proved | |
| AC-223 | R48.2 | `packages/server/tests/web/test_ledger.py::test_a_finding_is_validated_against_the_version_it_names_and_one_naming_none_follows_version_1` (D925: a REST write that names no version follows version 1, as contracts/openapi.yaml says) | unit | proved | |
| AC-225 | R48.3 | `packages/server/tests/unit/registry/test_registry_services.py::test_a_schema_its_meta_schema_refuses_is_not_published` | unit | proved | |
| AC-226 | R48.4 | `packages/server/tests/web/test_work.py::test_a_withdrawn_version_refuses_new_items_naming_its_fix_and_keeps_its_own` | unit | proved | |
| AC-227 | R49.3, R49.1 | `packages/server/tests/unit/execution/test_playbook_runs.py::test_a_step_started_while_the_step_it_waits_for_runs_is_refused_naming_it_and_stays_pending` | unit | proved | |
| AC-229 | R50.1 | `packages/server/tests/integration/test_execution_heartbeat.py::test_a_clock_an_hour_ahead_decides_no_lease_and_its_time_is_kept_only_as_reported` | integration | in part | A heartbeat drops the turn start time its client reports, so no reported time is stored yet |
| AC-240 | R52.9 | | release | release check | `restore-drill.yml` runs `tools/restore_drill.py --scale 0.1` on main: it archives WAL, kills PostgreSQL before an archive switch, restores the base backup with WAL replay, fails above 300 s of acknowledged data lost or 3,600 s to a verified database, and verifies the state against the journal as `baton verify state` does; it restores to the end of the archive rather than 2 minutes before the loss, checks the journal chains' links and heads instead of `baton journal verify`'s hash recompute, and runs at scale 0.1 rather than under the full NFR-6 load |
| AC-243 | R41.7 | `packages/devkit-import/tests/test_item_states.py::test_devkit_items_keep_their_ids_and_the_built_in_types_their_prefixes_name` (the files read) and `packages/server/tests/web/test_work.py::test_imported_devkit_items_keep_their_ids_as_the_built_in_types_their_prefixes_name` (the items imported) | unit | proved | |
| AC-245 | R43.1, R43.4 | `packages/server/tests/unit/coordination/test_claim_service.py::test_a_research_question_queues_like_a_file_and_its_waiter_gets_a_larger_token` | unit | proved | |
| AC-250 | R50.5 | `packages/server/tests/web/test_coordination_claims.py::test_a_retried_claim_answers_the_first_answer_marked_replayed_and_another_body_is_refused` | unit | proved | |
| AC-252 | R51.2, R51.5, R51.8 | `packages/server/tests/integration/test_as_of_refusals.py::test_a_board_as_of_tomorrow_or_two_years_ago_and_a_claim_sent_with_as_of_are_refused` | integration | proved | |
| AC-255 | R52.10 | | release | release check | `ci.yml` and `release.yml` run `tools/check_runbooks.py`, which fails naming each failure of the operations catalog without a complete runbook (`tools/tests/test_check_runbooks.py::test_a_catalog_entry_without_a_runbook_fails`) |
| AC-315 | R57.8 | `packages/server/tests/web/test_board_order.py::test_a_card_moved_to_the_top_shows_there_for_every_reader_journaled_with_its_mover_and_no_reason` | unit | proved | |
| AC-320 | R58.4 | `packages/server/tests/unit/work/test_archive_with_work_in_flight.py::test_held_claims_and_a_running_run_refuse_the_archive_and_once_gone_it_archives_read_only` | unit | in part | Not built: archiving withdraws no open take request; nothing in the work or inbox context handles the project's archive, so the take request stays open and `project.archived` never counts withdrawn requests |
| AC-322 | R58.7 | `packages/server/tests/unit/work/test_due_in_project_zone.py::test_an_item_due_jan_15_is_overdue_for_every_reader_only_from_midnight_in_madrid`, `console/projects/console/src/app/pages/project/tabs-model.spec.ts` ("says how far a due date is, or names the project’s zone to a reader elsewhere") | unit | proved | |
| AC-325 | R59.2 | `packages/server/tests/unit/identity/test_team_keeps_a_lead.py::test_the_only_lead_leaves_only_after_she_makes_another_member_a_lead` | unit | proved | |
| AC-330 | R28.13 | `packages/server/tests/unit/execution/test_crew_step_roles.py::test_lane_steps_answer_to_the_runs_owner_and_no_lane_or_agent_becomes_accountable` | unit | in part | Not built: devkit has no way to name the crew member it makes accountable for a kind of work (`StepCreate` takes an accountable member only and names no lane), so nothing records that member as the review step's responsible; a contract question for the Software architect |
| AC-332 | R26.11, R28.11 | `packages/server/tests/unit/execution/test_step_default_accountable.py::test_a_runs_steps_answer_to_its_plans_default_accountable_and_in_no_plan_to_its_owner` | unit | in part | Not built: a run started for an existing item of the plan belongs to no plan (`startPlaybookRun` takes a plan only for a run without an item), so its steps answer to its starter, not to the plan's default accountable |
| AC-339 | R56.8 | `packages/server/tests/integration/test_closed_work_take_requests.py::test_closing_work_withdraws_its_take_requests_and_a_new_one_is_refused_naming_that_it_is_closed` | integration | in part | Not built: a take request baton withdraws tells its requester nothing and the request carries no reason, so Ben is never told "DOC-3 is done."; the new take request's refusal says the item is closed, not that it is done |
| AC-345 | R55.1, R46.1, R59.5 | `packages/server/tests/unit/work/test_distribution_by_capability.py::test_a_distribution_by_capability_proposes_the_person_who_lists_it_and_the_apply_makes_them_responsible` | unit | proved | |
| AC-346 | R46.8, R55.3 | `packages/server/tests/unit/work/test_distribution_by_capability.py::test_an_agent_gets_no_more_than_its_person_has_free_and_the_next_step_goes_to_someone_else` | unit | proved | |
| AC-357 | R2.12 | `packages/server/tests/integration/test_viewer_grant.py::test_a_viewer_reads_the_board_and_every_write_of_hers_or_her_agents_is_refused_naming_the_role` | integration | proved | |
| AC-362 | R14.4 | `packages/cli/tests/test_commands.py::test_a_server_that_fails_every_call_says_a_read_changed_nothing_and_a_write_may_have_been_made`, `packages/cli/tests/test_commands.py::test_a_server_failure_names_its_request_id_and_exits_5` | unit | proved | The criterion's server fails every call; `baton task add` resolves its project with a read before it writes, and a failed read writes nothing, so the test fails each command's own call |
| AC-364 | R17.7 | `packages/server/tests/web/test_auth_chooser_three_organizations.py::test_a_person_of_three_organizations_reads_them_chooses_one_and_two_wrong_slugs_get_the_same_403`, `console/projects/console/src/app/sign-in/choose-organization.spec.ts` ("lists the person’s organizations as one gate of rows, each row one target") | unit, console | proved | |
| AC-368 | R16.23 | | process | release check | The UX designer walks the three journeys of R16.23 on the module prototype (`docs/design/prototypes/modules/`) and marks each of the prototype audit's 14 findings verified or reopened, before the Frontend engineer starts the modules: a design step, not a test |
| AC-429 | R26.9 | `packages/server/tests/web/test_plan_runs_belong.py::test_a_plan_refuses_a_run_of_another_project_and_one_it_does_not_hold_and_an_auditor_changes_nothing` | unit | proved | |
| AC-441 | R38.25, R38.13 | `packages/server/tests/mcp/test_chatgpt_refusal_contact.py::test_by_default_the_refusal_names_nobody_and_the_people_list_shows_the_admins`, `packages/server/tests/unit/identity/test_identity_domain.py::test_the_setting_nobody_names_no_admin_even_when_some_are_given` (the sentence's own rule, which the server never reaches: it reads no admin for the setting nobody) | integration, unit | proved | The access token's signature check is replaced; the rest is the server's |
| AC-442 | R38.25 | `packages/server/tests/mcp/test_chatgpt_refusal_contact.py::test_the_setting_admins_names_the_active_admins_by_display_name_only` | integration | proved | The access token's signature check is replaced; the rest is the server's |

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
| AB-05 | planned: `test_ab_05_agent_lesson_needs_confirmation.py` (`confirmLesson`) | planned | Senior engineer (Neo) |
| AB-06 | planned: `test_ab_06_long_handoff_context.py` | planned | Backend engineer (Tank) |
| AB-07 | [`e2e/scenarios/security/test_ab_07_foreign_session_handle.py::test_posting_events_to_another_members_session_answers_not_found`](../../e2e/scenarios/security/test_ab_07_foreign_session_handle.py), [`e2e/scenarios/security/test_ab_07_foreign_session_handle.py::test_claiming_through_mcp_with_another_members_handle_answers_not_found`](../../e2e/scenarios/security/test_ab_07_foreign_session_handle.py) | written | Backend engineer (Tank), AI engineer (Rama-Kandra) |
| AB-08 | [`e2e/scenarios/security/test_ab_08_foreign_tokens_in_pre_commit.py::test_a_pre_commit_with_bens_token_and_session_is_still_a_foreign_claim`](../../e2e/scenarios/security/test_ab_08_foreign_tokens_in_pre_commit.py) | written | Backend engineer (Tank) |
| AB-09 | [`e2e/scenarios/security/test_ab_09_lost_device_replay.py::test_a_lost_device_stops_working_within_five_seconds`](../../e2e/scenarios/security/test_ab_09_lost_device_replay.py) | written | Backend engineer (Tank) |
| AB-10 | planned: `test_ab_10_foreign_baton_url.py`, all three platforms | planned | DevEx engineer (Kid) |
| AB-11 | planned: `test_ab_11_headers_helper_for_another_server.py` | planned | DevEx engineer (Kid) |
| AB-12 | planned: `test_ab_12_copied_device_token.py` (another address through `X-Forwarded-For`) | planned | Backend engineer (Tank) |
| AB-13 | [`e2e/scenarios/security/test_ab_13_rotation_reuse.py::test_a_second_rotation_from_the_same_parent_revokes_the_family`](../../e2e/scenarios/security/test_ab_13_rotation_reuse.py) | written | Backend engineer (Tank) |
| AB-14 | [`e2e/scenarios/security/test_ab_14_revoked_session_token_on_replicas.py::test_a_revoked_session_token_fails_on_every_replica`](../../e2e/scenarios/security/test_ab_14_revoked_session_token_on_replicas.py) | written | Backend engineer (Tank) |
| AB-15 | planned: `test_ab_15_device_approval_page.py` (browser) | planned | Backend engineer (Tank), Frontend engineer (Trinity) |
| AB-16 | planned: `test_ab_16_user_code_brute_force.py` | planned | Backend engineer (Tank) |
| AB-17 | planned: `test_ab_17_device_code_flood.py` | planned | Backend engineer (Tank) |
| AB-18 | [`e2e/scenarios/security/test_ab_18_replay_with_foreign_installation.py::test_a_replay_with_another_installation_is_refused`](../../e2e/scenarios/security/test_ab_18_replay_with_foreign_installation.py) | written | Backend engineer (Tank) |
| AB-19 | planned: `test_ab_19_unverified_email_invitation.py` | planned | Backend engineer (Tank) |
| AB-25 | planned: `test_ab_25_connector_header_token.py` | planned | Backend engineer (Tank) |
| AB-26 | planned: `test_ab_26_step_up_for_privileged_operations.py` | planned | Backend engineer (Tank) |
| AB-27 | planned: `test_ab_27_destructive_annotations.py` (`baton_release`, `baton_handoff`, `baton_handoff_respond`, `baton_session_end`) | planned | AI engineer (Rama-Kandra) |
| AB-30 | [`e2e/scenarios/test_fail_open.py::test_a_replay_never_grants_back_in_time`](../../e2e/scenarios/test_fail_open.py) | written | Backend engineer (Tank), DevEx engineer (Kid) |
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
| AB-52 | [`e2e/scenarios/security/test_ab_52_cross_tenant.py::test_another_organizations_project_does_not_exist_for_acme`](../../e2e/scenarios/security/test_ab_52_cross_tenant.py), [`e2e/scenarios/security/test_ab_52_cross_tenant.py::test_acmes_project_does_not_exist_for_initech`](../../e2e/scenarios/security/test_ab_52_cross_tenant.py) | written | Backend engineer (Tank), Database engineer (Dozer) |
| AB-53 | planned: `test_ab_53_injection_probes.py` (fuzz) | planned | Backend engineer (Tank) |
| AB-54 | [`e2e/scenarios/security/test_ab_54_token_for_another_audience.py::test_a_token_for_another_audience_gets_the_resource_challenge`](../../e2e/scenarios/security/test_ab_54_token_for_another_audience.py) | written | Security engineer (The Keymaker) |
| AB-60 | planned: `test_ab_60_surface_switches.py` | planned | AI engineer (Rama-Kandra) |
| AB-61 | planned: `test_ab_61_log_scan.py` over the run's logs in the `artifacts` folder | planned | Backend engineer (Tank) |
| AB-62 | planned: `test_ab_62_commit_author_email.py` | planned | Backend engineer (Tank) |
| AB-63 | planned: `test_ab_63_erasure.py` | planned | Backend engineer (Tank), Database engineer (Dozer) |
| AB-64 | planned: `test_ab_64_console_markup.py` (browser) | planned | Frontend engineer (Trinity) |
| AB-65 | [`e2e/contract/devkit/test_import.py::test_a_modified_importer_sending_a_forged_audit_record_gets_nothing_in`](../../e2e/contract/devkit/test_import.py), [`e2e/contract/devkit/test_import.py::test_an_audit_record_past_a_reported_break_gets_nothing_in`](../../e2e/contract/devkit/test_import.py), [`e2e/contract/devkit/test_import.py::test_a_member_cannot_map_another_persons_identity_to_themself`](../../e2e/contract/devkit/test_import.py), [`e2e/contract/devkit/test_import.py::test_a_members_import_of_a_machine_it_does_not_map_gets_nothing_in`](../../e2e/contract/devkit/test_import.py) | written | Migration engineer (The Trainman) |
| AB-66 | planned: `test_ab_66_self_approval.py` | planned | Senior engineer (Neo) |
| AB-67 | [`e2e/scenarios/test_handoffs.py::test_an_accepted_handoff_moves_the_claim_with_a_new_token`](../../e2e/scenarios/test_handoffs.py) | written | Backend engineer (Tank) |
| AB-68 | planned: `test_ab_68_contributor_policy_and_break.py` | planned | Backend engineer (Tank) |
| AB-71 | planned: `test_ab_71_watch_links.py` (a symbolic link and a junction out of a mapped folder; macOS, Linux, Windows) | planned | DevEx engineer (Kid) |
| AB-72 | planned: `test_ab_72_notification_markup.py` (a display name with markup and a script in the notification; all three platforms) | planned | DevEx engineer (Kid) |
| AB-74 | planned: `test_ab_74_cloud_placeholders.py` (a OneDrive placeholder and a dataless File Provider file; macOS, Windows) | planned | DevEx engineer (Kid) |
| AB-75 | [`e2e/org_sign_in/test_browser_binding.py::test_a_deployment_callback_opened_in_another_browser_signs_nobody_in`](../../e2e/org_sign_in/test_browser_binding.py), [`e2e/org_sign_in/test_browser_binding.py::test_a_callback_refused_in_another_browser_is_used_up_for_its_starter_too`](../../e2e/org_sign_in/test_browser_binding.py), [`e2e/org_sign_in/test_browser_binding.py::test_an_entra_callback_opened_in_another_browser_signs_nobody_in`](../../e2e/org_sign_in/test_browser_binding.py), [`e2e/org_sign_in/test_browser_binding.py::test_a_planted_callback_gives_the_victims_connector_no_token_of_the_attackers_member`](../../e2e/org_sign_in/test_browser_binding.py) | written | Security engineer (The Keymaker) |
| AB-76 | [`e2e/org_sign_in/test_browser_binding.py::test_a_link_url_completed_in_another_persons_browser_links_nobody`](../../e2e/org_sign_in/test_browser_binding.py), [`e2e/org_sign_in/test_browser_binding.py::test_a_link_url_completed_with_the_starters_login_cookie_in_another_persons_browser_links_nobody`](../../e2e/org_sign_in/test_browser_binding.py), [`e2e/org_sign_in/test_browser_binding.py::test_a_provider_test_completed_in_another_persons_browser_records_nothing`](../../e2e/org_sign_in/test_browser_binding.py), [`e2e/org_sign_in/test_browser_binding.py::test_a_provider_test_completed_with_the_admins_login_cookie_in_another_persons_browser_records_nothing`](../../e2e/org_sign_in/test_browser_binding.py) | written | Security engineer (The Keymaker) |
| AB-77 | [`e2e/org_sign_in/test_sign_in_start_limit.py::test_a_loopback_flood_naming_a_new_address_each_time_gets_429_on_the_21st_start`](../../e2e/org_sign_in/test_sign_in_start_limit.py) | written | Security engineer (The Keymaker) |

`e2e/harness/tests/test_traceability.py` keeps both maps true: every listed test exists and names its id in
`criteria(...)`, every `criteria(...)` id is in a map, and every e2e case of abuse-cases.md has a row.

## Gaps and open decisions

- **Keycloak on the macOS and Windows runners.** ADR 0022 names a native PostgreSQL there, not Keycloak, yet every
  scenario signs people in. The harness accepts `BATON_E2E_KEYCLOAK_URL`; the job needs a native Keycloak (Java 21) or
  another way in.
- **AB-07 names `session-not-found`.** The contract's `ProblemType` has `not-found`; the scenarios follow the contract.
- **Timing bounds of AC-40.** The scenario reads the hook's decision time from its `BATON_DEBUG` line (`answered in
  N ms` from the hook's start) and holds it to 50 ms; the process start budget is held by
  `packages/cli/tests/hook/test_start_time.py`, so the scenario keeps no whole-process bound (measured 45 to 61 ms
  under an 18-core CPU load, decisions 23 to 30 ms).
- **Lease time.** AC-12 runs with the policy's shortest lease (2 minutes): leases use database time, which a scenario
  cannot advance.
- **The suspension window.** The window is days long and follows the database clock, which a scenario cannot
  advance. `quiet_for` moves every identity's last accepted sign-in of a member back (the deployment provider's
  counts too while the provider is not required), and `provider_on_for` moves the provider's turn on back with no
  trigger (`turned_on_at` is tracked in history, whose row-level security admits only the organization's own unit).
  Both use the database's own `now()`; they are the only state the sign-in scenarios write outside the API.
- **The principal cache.** A resolved token is cached for 2 seconds per replica, so a token answers as it did until
  then: the suspension scenarios wait those 2 seconds (`past_the_principal_cache`) before each read that follows a
  change.
- **Jobs on a schedule.** The hourly `sign_in.refusals_counted`, the window's 2-day notice, the expiry of links and
  the daily domain check run on cron schedules a scenario cannot trigger. The scenarios prove what the jobs read (the
  counts past 60 an hour); the entries the jobs write need a way to run a job now in the test profile.
- **The CLI and the chats (AC-382).** `test_cli_sign_in.py` signs a new laptop in through the organization's
  provider and approves its device code; a connector's sign-in through Keycloak's federation to baton's broker waits
  for the broker and the federated `baton` realm (ADR 0049 decision 13).
- **The once-a-day notice across replicas (AC-395).** It is kept in a per-process rate limiter: the restart scenario
  shows a second notice the same day. It stays red until the server keeps the day in the database.
- **A returning person's link (AC-401).** `createIdentityLinks` skips a member already linked to the provider, so a
  reactivated member whose old identity is still linked gets no link for the new one: the contract and AC-401
  disagree, and the scenario stays red until that is decided.
- **The replay in three calls (AC-406).** It needs 1,200 buffered events over three calls; the harness has no way
  yet to fill the CLI's outage buffer that fast.
- **The real tenants (AC-384).** One sign-in with a real Entra ID tenant and one with a real Google Workspace are a
  release check with their date, outside the suite.

See also: [abuse cases](../security/abuse-cases.md), [controls](../security/controls.md),
[hooks contract](../../contracts/hooks.md), [layout](../architecture/layout.md).
