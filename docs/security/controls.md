# firefly baton v1: security controls per implementer

The security requirements each implementer builds into firefly baton v1, with the test that proves each one. They
come from the [threat model](threat-model.md) (threat ids `TM-…`) and are exercised end to end by the
[abuse cases](abuse-cases.md) (`AB-…`). The bar for the API and console is OWASP ASVS level 2 (NFR-15).

## How to use this page

- Each control has an owner, the requirement, and its **proof**: a test that fails when the control is missing.
  Write the proof with the control, in the same pull request, and check it fails without the control
  (`dev test prove`).
- **Pending** marks a control that waits for a contract change or a tech lead decision (threat model,
  [Decisions for the tech lead](threat-model.md#decisions-for-the-tech-lead) and
  [Changes the contracts must carry](threat-model.md#changes-the-contracts-must-carry)). Build the rest as written.
- Where a control and a contract disagree, the contract wins until the Software architect changes it; tell the
  Security engineer (The Keymaker) with `dev crew ask --to keymaker`.

## Contents

- [Rules for every implementer](#rules-for-every-implementer)
- [Backend engineer (Tank)](#backend-engineer-tank)
- [Senior engineer (Neo)](#senior-engineer-neo)
- [Database engineer (Dozer)](#database-engineer-dozer)
- [AI engineer (Rama-Kandra)](#ai-engineer-rama-kandra)
- [Security engineer (The Keymaker): `mcp-oauth`](#security-engineer-the-keymaker-mcp-oauth)
- [DevEx engineer (Kid)](#devex-engineer-kid)
- [Frontend engineer (Trinity)](#frontend-engineer-trinity)
- [Migration engineer (The Trainman)](#migration-engineer-the-trainman)
- [CI, release and deployment: Release engineer (Link)](#ci-release-and-deployment-release-engineer-link)
- [QA engineer (Mouse)](#qa-engineer-mouse)

## Rules for every implementer

1. Deny by default: an operation, tool, resource or event without an explicit authorization rule is refused.
2. Authorization per operation **and** per object: the caller's organization role ∩ project role ∩ token scopes,
   and ownership of every id the request names (sessions, claims, devices, handles).
3. Validate every input at the boundary against the contract's schema, with `extra = "forbid"` on request models.
4. Never put a secret, a token, an email, a display name, free text or file contents in a log line, a span
   attribute, a metric label, an exception message, or a journal payload.
5. Bound parameters only in SQL; no SQL text outside the persistence adapters and migrations (AGENTS.md).
6. Every string a person or agent can set reaches another agent only through `frame()` or `sanitize_inline()`
   (C-BE-15).
7. Database time only for leases and expiry.
8. New dependencies need the tech lead's agreement and a lockfile entry; no `pip install`, no `npx --yes`.

## Backend engineer (Tank)

Identity, sessions, coordination, journal, live stream, ledger, handoffs, `shared.kernel`, `shared.web`, the hook
endpoints.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-BE-01 | The authentication filter accepts baton tokens only in `Authorization: Bearer`; checks the format and the CRC32 check before any database call (malformed answers 401 with no lookup); looks up SHA-256 through `baton_resolve_token`; refuses expired, revoked, rotated-past-grace tokens and tokens of deactivated members; the 2-second cache is evicted by `NOTIFY baton_token_revoked` | Unit: each refusal case; a malformed token makes no database call; integration: revocation fails on a second replica within 5 s (AB-14) | TM-02 |
| C-BE-02 | Every operation declares `x-baton-authorization`; startup fails when a route has none; effective rights are computed per request from current roles and grants, never stored in the token | Contract test over every operation of `openapi.yaml`; unit: a role change takes effect on the next call after cache eviction | TM-16 |
| C-BE-03 | Console BFF: per-login `state`, `nonce` and PKCE S256 kept server-side; ID token `iss`, `aud`, `azp`, `exp`, `nonce` checked; a new session id after login; `return_to` accepts only relative console paths; logout ends the session row; `Cache-Control: no-store` on every `/auth/*` answer | Unit per check; integration with Keycloak: a replayed callback, a foreign `state` and an absolute `return_to` are refused | TM-22 |
| C-BE-04 | First sign-in through an invitation needs `email_verified = true` and the invitation's issuer; invitations are single use and expire; group join reads a realm group claim from an admin-managed mapper only | Integration (AB-19) | TM-14 |
| C-BE-05 | Device authorization: approval requires an OIDC sign-in under 5 minutes old (`max_age=300`); the page data carries requester IP country, network, platform, proposed name and the approver's own country; no `verification_uri_complete` in the code response; 5 failed code entries per console session per 10 minutes, then a 10-minute block; 10 code requests per IP per 10 minutes; at most 1,000 pending rows; device name defaults to `<platform> device <n>` when the hostname looks like a person's name; a new-device notice to the member's inbox and email | e2e AB-15 to AB-17; unit: the code response has no completion URI | TM-04, TM-26 |
| C-BE-06 | Notices with one-click revoke: first call of each new (member, OAuth client) connector; first use of a device token from a new network (/24 for IPv4, /48 for IPv6, or a new ASN) | e2e AB-12, AB-21 | TM-02, TM-03 |
| C-BE-07 | Service and delegated tokens: scopes fixed at issue, never `admin`; last use time and country shown; issued only while the `api_tokens` surface is on | Unit: issuing with `admin` is refused; e2e: with the switch off, use answers 403 `surface-disabled` | TM-17 |
| C-BE-08 | Step-up for privileged operations: `admin` is never a scope of device, session, connector, runner, or header tokens. Organization settings, surface switches, role changes, member removal, revocation of others' devices and tokens, service accounts and their tokens, delegations of others, runner environments, policy defaults, publishing and withdrawing registry definitions, project playbooks included (D116, D128; a maintainer from the console with a sign-in under 15 minutes, `require_recent_sign_in`), identity maps of imports that name other members (D125), project policies (a maintainer of the project, from the console session with a sign-in under 15 minutes, D119), data request approval and erasure need the console session with `auth_time` under 15 minutes, or a one-hour admin token issued after a fresh device approval (`baton login --admin`) | e2e AB-26, AB-68 | TM-16 |
| C-BE-09 | `baton admin bootstrap` refuses when any organization exists; the last active admin cannot be removed or demoted | Unit for both refusals | TM-16 |
| C-BE-10 | Runner exchange: `iss`, `aud` and the environment claim equal the mapping; `alg` in RS256 or ES256; `exp - iat` at most 1 hour; `jti` single use for its lifetime; `member_claim = sub` maps through an explicit per-member value; `email` only with `email_verified = true`; `jwks_uri` fetched over HTTPS only, private, loopback and link-local ranges refused after resolution, no redirects, 2 s timeout, 64 KiB cap; runner tokens 12 hours (pending the ADR's correction from 30 days) | Integration AB-28 | TM-25 |
| C-BE-11 | Device token rotation: each token records its family; a rotated token presented after its 10-minute grace, or a second rotation from the same parent, revokes the family and ends the device's sessions, journaled `token.revoked` with reason `compromised` and a notice | e2e AB-13 | TM-02 |
| C-BE-12 | Handles belong to the caller: `{sessionId}` of hook endpoints must be the session token's own session, or a session of the device token's device; `session_hint` is used only when it names a session of the caller's member and device; otherwise 404 or "ambiguous" | e2e AB-07, AB-08 | TM-12 |
| C-BE-13 | A presented `held_tokens` entry counts only when the claim's holder is the caller's session, one of its lanes, or the caller's member for a lock; fencing numbers are never treated as secrets | e2e AB-08; unit in the claim scope | TM-12 |
| C-BE-14 | Replay: the device is the token's; a `device_install` that disagrees is refused and journaled; at most 500 events per call and 10,000 per device per day; replay never grants or extends a claim | e2e AB-09, AB-18 | TM-12, TM-26 |
| C-BE-15 | `shared.kernel.text`: `frame(text, author, role, limit)` and `sanitize_inline(value, limit)`. Both apply NFC; remove C0 and C1 controls (except `\n` in `frame`), bidirectional controls (`U+061C`, `U+200E`, `U+200F`, `U+202A` to `U+202E`, `U+2066` to `U+2069`), zero-width characters (`U+200B` to `U+200D`, `U+2060`, `U+FEFF`), Unicode tag characters (`U+E0000` to `U+E007F`) and the variation selector supplement (`U+E0100` to `U+E01EF`); replace `«` with `‹` and `»` with `›`; neutralize `[baton` (as `[ baton`); cut at the limit on a code point boundary with `…`. `sanitize_inline` also removes newlines and caps names at 80 characters. The author and role inside the frame header pass through `sanitize_inline` | Property tests (Hypothesis): for any input, the output has exactly one header, no removed code point, and the text never closes the frame early; fixtures AB-02 to AB-04 | TM-01 |
| C-BE-16 | Agent-facing answers (hook answers, conflict text, notices) are built from fixed templates whose slots take only framed or sanitized values; baton's own text never asks the agent to run anything except baton's fixed commands | A test renders every template with the hostile fixture set of AB-04 and checks each slot | TM-01 |
| C-BE-17 | SSE: visibility checked per event at fan-out against a rights cache evicted on team, grant, role and visibility changes; token revocation, console logout and member deactivation close the member's streams within 5 s; reconnect replay applies the same filter | e2e AB-37 | TM-19 |
| C-BE-18 | SSE limits: 5 concurrent streams per member, 2 per console session, 500 per replica (503 with `Retry-After` beyond); replay reads pages of 500 within the 2-hour window | e2e AB-36 | TM-19 |
| C-BE-19 | Claim complexity: pattern at most 1,024 characters, 32 segments, 8 wildcards, 64 characters per wildcard segment (pending the claims.md change); an overlap step budget per request answering 422 `pattern-too-complex`; candidate overlap computed before the scope lock and re-checked only for candidates that changed; at most 500 live claims and 50 waits per session | Property test with worst-case generated patterns under 50 ms per pair; e2e AB-35 | TM-11 |
| C-BE-20 | Rate limits (token bucket, per replica with a shared PostgreSQL counter for unauthenticated paths): mutations 50 per second per principal, `createClaim` and checks 20 per second per session, device code requests 10 per IP per 10 minutes, code entry 5 per console session per 10 minutes, replay as C-BE-14, `/v1/meta` and discovery 60 per IP per minute; 429 with `Retry-After` | e2e AB-16, AB-17, AB-39 | TM-11, TM-26 |
| C-BE-21 | Every in-process cache key (tokens, policy, lessons, rights, member status) starts with the organization id | Unit: a lookup under another organization misses (AB-52) | TM-27 |
| C-BE-22 | Logging: a filter on every logger and span processor redacts the `btn_` format, JWT-shaped strings, `Authorization` and `Cookie` values, and the `code`, `state` and `device_code` parameters; access logs drop query strings of `/auth/callback` and `/v1/auth/*`; structured logs carry member ids only | Unit: each pattern is redacted; e2e AB-61 | TM-18 |
| C-BE-23 | Response headers: `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on authenticated answers; CORS allows no credentialed cross-origin requests | Contract test of headers on each route class | TM-22 |
| C-BE-24 | Problem details carry no stack traces, SQL, internal ids of other organizations or existence hints (404 for invisible resources, R1.5) | Unit: the exception handler on an internal error; e2e AB-52 | TM-27 |
| C-BE-25 | Request limits: REST bodies 1 MiB (import batches 8 MiB), JSON depth 32, arrays as the contract caps them, hook events 10,000 paths | Contract tests at each limit plus one | TM-26 |
| C-BE-26 | Journal verification checks the chain against every retained external checkpoint since the last retention checkpoint (each `last_hash` at its `last_seq`, each `prev_checkpoint` link), reading the sink, not only the database copy; the result names the anchoring checkpoint | Integration AB-56, AB-57 | TM-06 |
| C-BE-27 | Checkpoint sink: write failures retried and counted; an alert when the newest external checkpoint of any changed chain is older than 2 hours; readiness reports the sink state | Integration: a failing sink raises the alert metric | TM-06 |
| C-BE-28 | Journal export carries ids and commitments; texts are included only with `journal:export` and the reader's text visibility | e2e: an auditor export without text rights holds no text | TM-09 |
| C-BE-29 | Data subject requests: erasure approved by an admin (C-BE-08), executed with C-DB-08; the export artifact is generated for the member only and downloaded once with the member's authentication | e2e AB-63 | TM-21 |
| C-BE-30 | Commit records hold no email and no hash of one in hashed content: the author maps to a member id, or a keyed HMAC kept outside hashed content (pending events.md) | e2e AB-62 | TM-20 |
| C-BE-31 | The server decides whenever reachable: hook answers come from the server; the CLI's cached policy applies only offline; replayed edits inside foreign claims are reported as `conflict.after_outage` with a notice to the holder | e2e AB-30 | TM-05 |
| C-BE-32 | Bypass detection: commit and push paths without a recorded intent are counted per project and device; fail-open events from replays are counted with an alert above the project's baseline; hook state changes are journaled | e2e AB-30, AB-32, AB-33 | TM-05 |
| C-BE-33 | Connector header tokens (pending D-2): a dedicated kind, 30 days, no rotation, bound to one `connector` device, scopes chosen at issue, never `admin`, `import` or `journal:export`, accepted only while the Claude connectors surface is on | e2e AB-25 | TM-15 |
| C-BE-34 | Surface switches are enforced at every entry: MCP (connectors, ChatGPT app, header tokens) and REST (service, delegated and operator tokens under `api_tokens`); the console and local devices are always on | e2e: each family off answers 403 `surface-disabled` naming the surface and organization | TM-09 |
| C-BE-35 | Person confirmations (D169, ADR 0047): with a device token, each of the 29 operations that carry `X-Baton-Confirmation` makes a write an agent's token could not make only with a confirmation the person approved in the console; without one it changes nothing, records a pending `pcf_` in its own unit and answers 403 `person-confirmation-required`. The confirmation binds member, device, operation, method, path, the SHA-256 of the query string sorted by name then value, and the SHA-256 of the RFC 8785 body; the write takes its row `FOR UPDATE` in its own transaction, checks approved, unused and `expires_at > now()` (5 minutes, database time), then sets it `used`. The refused call stores nothing under its `Idempotency-Key`. The summary is built from the validated request in baton's fixed words, names every field it sets and its target, and a request it cannot summarize in full answers 403 `person-required`. At most 5 pending per member (429 `rate-limited`); `approvePersonConfirmation` from the console session only; `getPersonConfirmation` to its member and asking device only (404 otherwise); the four `person_confirmation.*` entries journaled without digests or summary | Integration per operation: no header answers 403 and changes nothing; an approved confirmation replayed on another device, another board's query, another body, after use or after 5 minutes answers 403; the retry with the same key runs the write once; a summary test per operation compares the named fields with the fields the write changes; a sixth pending answers 429 | TM-28 |
| C-BE-36 | The assignment rule never takes its caller's word for the person: `channel_of` returns the confirmed chat channel only when the principal is an OAuth grant to a chat connector (token kind `oauth`, surface `claude_connectors` or `chatgpt_app`, trust `mcp_connector`) and `session_is_own_chat` holds; for any other principal `confirmed_tool` answers 409 `session-not-eligible`. The person confirmation service (C-BE-35) makes the device token the person through its own checked path, never through these flags | Unit: `channel_of(…, confirmed_tool=True, session_is_own_chat=True)` refuses a device token at `/mcp`, a session token and a header connector token, and still gives the confirmed chat channel to an OAuth chat connector | TM-29 |

## Senior engineer (Neo)

Portfolio, work items, plans, notes, search, reports, inbox, knowledge, and the briefing composer.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-SN-01 | The briefing composer and every agent-facing text of portfolio, work, inbox and knowledge use `frame()` and `sanitize_inline()` (C-BE-15) for every person-written string: note digests, item titles, Now items, others' locks, lesson titles and preventions, comments, decision options, request text | Briefing test with the AB-04 hostile fixtures in every list; AB-05, AB-06 | TM-01 |
| C-SN-02 | Lesson provenance (pending D-4): lessons written with a trust other than `console` or `device_cli` reach only their author's sessions until a person confirms them; recalled lessons show their author and trust | e2e AB-05 | TM-01 |
| C-SN-03 | One "visible projects" helper backs lists, search, reports, overview and the trace walk; search never returns a document of an invisible project; totals with per-member time need 3 members (D21) | Integration: Ben's search never returns Ana's team-only project; a report over 2 members answers `suppressed` | TM-27 |
| C-SN-04 | Versioned writes check the version and the reason rules; request models list their fields explicitly (`extra = "forbid"`), so no field such as `org_id`, `author` or `state` can be set through a body | Unit: a body with an extra field answers 422 | TM-16 |
| C-SN-05 | Approvals: the approver is a person other than the producing member and never the producing session; agent approvals only where the policy allows them (R33.6, D10) | e2e AB-66 | TM-16 |
| C-SN-06 | Plan bodies, notes and comments are stored and returned as text; the server never renders them to HTML | Unit: the API returns the raw text with its `author` object | TM-22 |

## Database engineer (Dozer)

Persistence adapters, migrations, `shared.persistence`, `deploy/postgres`. The findings were sent as DB-1 to
DB-12 and the Database engineer reproduced and accepted each, adding the partition policy finding (C-DB-13); the
control ids match.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-DB-01 | A `NOLOGIN` role `baton_resolver`, without `BYPASSRLS`, owns `baton_resolve_token`, `baton_resolve_console_session`, `baton_due_organizations` and `baton_organization_by_slug`, and reads through `resolver_read` policies (`FOR SELECT TO baton_resolver USING (true)`) on only the tables those lookups need; each function returns the minimum columns; `baton_owner` stays `NOBYPASSRLS` | Integration: with `baton.org_id` unset each function returns its row, and a plain `SELECT` on `tokens` as `baton_app` returns none (AB-51) | TM-07 |
| C-DB-02 | Every definer function and trigger function sets `search_path = pg_catalog, baton, pg_temp` and schema-qualifies relations; `REVOKE TEMPORARY ON DATABASE … FROM PUBLIC`; `REVOKE CREATE ON SCHEMA public FROM PUBLIC` | Integration AB-51; a migration test reads `proconfig` of every definer function | TM-07 |
| C-DB-03 | `baton_reject_mutation()` and `texts_immutable` are `SECURITY INVOKER`; the maintenance exemption is a transaction-local flag set only inside the retention and erasure definer functions, together with the role check | Integration AB-50 with a scratch role holding `UPDATE` and `DELETE` | TM-07 |
| C-DB-04 | The chain head is locked through a definer function `baton_journal_lock_head(org, chain)`; `baton_app` has no `UPDATE` on `journal_heads`; a trigger on `journal_heads` allows updates only from the chain guard | Integration AB-50; a duplicate `(chain, seq)` in two months cannot be inserted | TM-06, TM-07 |
| C-DB-05 | Token-issuing operations store their idempotent response without the secret; a replay revokes the token issued under that key and returns a new one in the same shape | Integration AB-55 | TM-08 |
| C-DB-06 | The unit of work sets `baton.org_id`, `baton.member_id` and `baton.request_id` with `SELECT set_config($1, $2, true)` and bound values, the organization validated as a UUID first; no `SET LOCAL` built from strings | Unit: a request id with `'; --` is stored as data; the Semgrep rule of C-CI-04 | TM-07 |
| C-DB-07 | `data_requests.artifact_ref` stores the SHA-256 of a 256-bit random reference; single use; 24 hours | Integration: the column holds 32 bytes; a second download answers 404 | TM-21 |
| C-DB-08 | Erasure also scrubs `idempotency_keys.response_body`, `session_notices.payload`, inbox items, `live_events`, `imports.identity_map`, `imports.report` and `members.placeholder_identity` for the member | e2e AB-63 | TM-21 |
| C-DB-09 | Backup retention at most 30 days; the restore procedure re-applies every `member.erased` of the organization chain before writes open; the monthly drill includes a canary erasure | Restore drill record (AB-63) | TM-21 |
| C-DB-10 | `pyfly` schema tables hold no token and no authorization state; if they hold principal data, they get `org_id` and the tenant policy | Integration AB-38: a 2025-11-25 session row contains no `Authorization` value | TM-27 |
| C-DB-11 | `baton_owner` credentials are issued only to the migration job from the secret manager, never in the server's environment; `log_connections` on, with an alert on `baton_owner` logins outside a migration | Deployment check in `deploy/postgres` | TM-06 |
| C-DB-12 | `device_authorizations` has no list query, a cap of 1,000 pending rows enforced in the insert, and hourly cleanup | Integration: an insert past 1,000 pending rows fails | TM-26 |
| C-DB-13 | `baton_journal_ensure_partitions` revokes every grant on each new partition and gives it its own forced tenant policy, so a partition read directly obeys RLS | Integration: `baton_readonly` and `baton_app` read zero rows from a partition by name with the setting unset | TM-07 |

## AI engineer (Rama-Kandra)

The MCP adapter, except `oauth/`.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-AI-01 | baton's middleware runs before pyfly's transport: authentication, the 401 and 403 challenges of mcp-auth.md, allowed hosts and origins (DNS rebinding), 64 KiB bodies | MCP test suite: a request with a foreign `Origin` or `Host` is refused; AB-54 | TM-03 |
| C-AI-02 | A `session` argument resolves only to a session of the caller's principal (member and connector device, or the token's device); otherwise `not-found`, the same as an unknown id | MCP test AB-07 | TM-12 |
| C-AI-03 | Text parts frame every authored string through C-BE-15; the renderer never concatenates person-written text itself; budgets of the overview hold | A test per tool with the AB-04 fixture set | TM-01 |
| C-AI-04 | `destructiveHint: true` on `baton_release`, `baton_handoff`, `baton_handoff_respond` (pending mcp-tools.json) and `baton_session_end` | Annotation test (R11.8) fails when any of them is false; AB-27 | TM-23 |
| C-AI-05 | No row in `pyfly_mcp_sessions` before a token validates | MCP test AB-38 | TM-26 |
| C-AI-06 | Surface switches checked on every tool call; the tools that return person-written text (`baton_plan_get`, `baton_search`, `baton_briefing`, `baton_status`) follow decision D-1 for chat surfaces | e2e AB-60 | TM-09 |
| C-AI-07 | Resources are filtered by the caller's rights (resource-not-found otherwise); prompts include other people's text only framed | MCP tests per resource and prompt | TM-01, TM-27 |
| C-AI-08 | Tool errors carry the REST problem details only, with no stack trace or SQL | MCP test with an injected internal error | TM-27 |
| C-AI-09 | At `/mcp` a device token never counts as the person: a tool whose write needs the person (D169) answers `person-required` to a device token sent through a header helper, and no confirmation flow exists there; `X-Baton-Confirmation` is ignored at `/mcp` | MCP test per such tool with a device token. Built: `oauth/filter.py` sets trust `mcp_device` for device and session tokens; unit and PostgreSQL tests of a device token whose client calls itself `claude-ai` | TM-28 |
| C-AI-10 | The chat hosts are recognized by their exact client names (the names claude.ai, Claude Desktop and ChatGPT send, as the connector release check records them); any other name, `Claude Code` and SDK names included, is host `other` or its own coding host, never `mcp:claude-ai`; `own_chat_session` keeps requiring the OAuth chat connector grant as well | Unit: `host_of` of `Claude Code`, `claude-agent-sdk`, `Claude Code (VS Code)` and `my-claude-bot` is not `claude-ai`; the known chat names still are | TM-29 |

## Security engineer (The Keymaker): `mcp-oauth`

`integration/mcp/oauth/` and `deploy/keycloak/`.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-SE-01 | Claude connectors under R40 (pending D-5): per-user dynamic registration with Trusted Hosts extended to `claude.ai` and `claude.com`; `baton-claude` kept as a public fallback client with PKCE S256 and exact redirect URIs; its secret is never relied on | Integration: registration with a `claude.ai` redirect succeeds, any other host fails; the release spike (R38.16) | TM-03 |
| C-SE-02 | JWT validation: signature through pyfly's bounded JWKS (one refresh per 60 s); `alg` RS256 or ES256; `iss` exact; `aud` contains one of the two canonical resource URIs exactly, `/mcp` or `/mcp/all` (D209), never one with a query; `azp` a known baton client; `typ` claim `Bearer`; `exp` and `nbf` with 30 s leeway; `sub` with `iss` maps to an active member (2-second cache evicted on deactivation) | Unit per check; integration AB-20 | TM-03 |
| C-SE-03 | Protected resource metadata at both well-known paths with `resource` equal to the public origin's `/mcp`, and at `/.well-known/oauth-protected-resource/mcp/all` with `resource` `/mcp/all`; each challenge names the document of the resource the request called; challenges as mcp-auth.md | Unit on the documents and challenge headers (AB-54) | TM-03 |
| C-SE-04 | Connector revocation: a watermark per (member, client), set when the connector device is revoked and when the member is deactivated; JWTs whose `auth_time` precedes it are refused and no connector device is re-created; after the revocation commits, baton revokes the member's consent and sessions for that client through its Keycloak admin client (`manage-users` on the baton realm only), tried at most three times, and journaled | Integration AB-23 | TM-13 |
| C-SE-05 | Consent: `Consent Required` on registered clients; the consent screen text names the vendor and says "Continue only if you started this from your own account"; first-call notices through C-BE-06 | Red team AB-21; a realm export test checks the consent settings | TM-03 |
| C-SE-06 | Registration abuse: a job deletes dynamically registered clients with no successful sign-in within 24 hours; the cap sized at 5 clients per member; an alert at 80 % | Integration AB-22 | TM-26 |
| C-SE-07 | Realm hardening in `realm-baton.json`: self-registration off; `email` and group attributes read-only for users; brute-force detection on; PKCE S256 required by client policy; access tokens 10 minutes, refresh rotation, SSO idle 8 hours; the audience mapper only on the `baton-mcp` optional scope; no client credentials grant for registered clients; the admin console not exposed on the public host | A realm test that loads the export and asserts each setting | TM-03, TM-14 |

Status after the `mcp-oauth` and `oauth-hardening` steps (2026-12-21):

| Id | Built in | Proof | Not built yet |
| --- | --- | --- | --- |
| C-SE-01 | `deploy/keycloak/realm-baton.json` (Trusted Hosts, `baton-claude` public); `identity/application/connectors.py` reads a registered client's vendor from its redirect URIs through the `baton-resource` admin client (`view-clients`; the `kc-admin-api` scope and the scope mappings that make its token work) | Keycloak suite: registration from an untrusted sender, or with any other redirect host, is refused, also on a later update with the registration access token; a dynamically registered Claude client reaches `/mcp`; unit: the vendor of each redirect set | The release check on real accounts: [connector-release-check.md](connector-release-check.md), the developer's |
| C-SE-02 | `integration/mcp/oauth/tokens.py` on pyfly's `JWKSTokenValidator`; `identity/application/connectors.py` for the member | Unit: one test per check (audience, issuer, `typ`, `azp`, `auth_time`, `sub`, `exp` with 30 s, `nbf`, `alg: none`, HS256 with the public key, a foreign key, rotation, random `kid`); Keycloak suite: a realm token is accepted at `/mcp`, the console's token and an unknown issuer's are refused | — |
| C-SE-03 | `integration/mcp/oauth/metadata.py`, `challenges.py`, `filter.py` | Unit: the document and each challenge; Keycloak suite: the document names the realm | — |
| C-SE-04 | The watermark check and the device re-creation in `identity/application/connectors.py`; the watermarks at deactivation and the Keycloak revocation after the commit (3 attempts, 1 s and 4 s apart, journaled as `operation.reported`) in `identity/application/connector_revocations.py`; `DELETE users/{sub}/consents/{client}` in `identity/adapters/oidc/keycloak.py` | Unit: a revoked connector stays revoked until a sign-in after the revocation; retries, refusals and journal entries; watermarks at deactivation. Keycloak suite: after a device revocation the connector's offline refresh token answers `invalid_grant` and its access token 401 at `/mcp` | — |
| C-SE-05 | Consent Required on registered and `baton-claude`; first-call notice `DeviceRegistered` | Realm unit test; unit: one notice at the first call | The vendor-named consent text for registered clients (Keycloak sets it per client, after registration) |
| C-SE-06 | Max Clients in the realm; the hourly job in `identity/application/registered_clients.py` marks a registered connector client unused (`baton.unused-since`), deletes it after 24 hours unused (no active connector device, no session), journals the deletion, and puts a notice in every admin's inbox at 80 % of the cap, at most once a day | Unit: marking, deletion at 24 hours, what keeps a client, baton's own and foreign clients untouched, the threshold and the daily notice; Keycloak suite: an unused client is deleted and one in use kept | — |
| C-SE-07 | The realm, plus the client policy that keeps every client with the MCP audience public | Realm unit tests; the Keycloak suite imports the file with `--import-realm` | — |
| C-BE-05, C-BE-06 | `DeviceRegistered` at a device login and at a connector's first call; `ConnectorTokenExpiring` 7 days before a connector token ends (hourly job) | Unit tests; the inbox turns both into notices (Senior engineer) | Email delivery |

## DevEx engineer (Kid)

CLI, SDK, hooks, git hooks, packaging, `integrations/`.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-DX-01 | Windows launcher: Claude Code exec-form entries use the absolute path of the installed `baton` launcher written at install time; a Windows spike verifies whether Codex's hook shell and Claude Code's process spawn search the working directory, and the Codex entry is changed accordingly (pending hooks.md) | e2e AB-41 on Windows | TM-10 |
| C-DX-02 | The installation id is a random 128-bit value created at the first login, kept in the state folder (user-only) and the credential store; only its SHA-256 is sent; machine ids are never read | Unit: no call reads `MachineGuid`, `IOPlatformUUID` or `/etc/machine-id`; AB-42 | TM-02 |
| C-DX-03 | Credentials are stored per origin; a token is sent only to the origin it was issued for; `BATON_URL` selects among logged-in origins, and an unknown origin is refused with a warning | e2e AB-10 | TM-02 |
| C-DX-04 | `baton mcp-headers` prints a session token, never the device token; when the host passes the server URL (environment of the helper), it refuses any server that is not the login origin's `/mcp` | e2e AB-11 | TM-02 |
| C-DX-05 | Windows Credential Manager persistence `CRED_PERSIST_LOCAL_MACHINE`; one secret per entry under 1,280 characters | e2e AB-40; unit on the backend's `persist` property | TM-02 |
| C-DX-06 | Never a token file. Linux without a Secret Service: the persistent kernel keyring (`keyctl_get_persistent`, falling back to the user keyring), permissions possessor all and user view and read, timeout equal to the token's expiry; containers and CI: `BATON_TOKEN` only; `baton doctor` reports the weaker store | e2e AB-40, AB-42 | TM-02 |
| C-DX-07 | The hook parsers keep an allowlist of fields per host (paths, ids, tool names, outcomes, durations); tool input contents, prompt text and transcripts never reach the canonical event, the buffer, or a log | Fixture test: every fixture's event and buffer line contains no field outside the allowlist; a `Write` fixture's content string appears nowhere in the output | TM-18 |
| C-DX-08 | Hook input limits: stdin read capped at 4 MiB; at most 10,000 paths per event; a parse error allows, warns once, and reports keys only | Unit at each limit | TM-26 |
| C-DX-09 | The data directory is user-only (`0700`, the user's ACL on Windows); `baton doctor` checks it | Unit per platform in CI | TM-02 |
| C-DX-10 | Renderers place only the server's text; they never add payload text; output JSON is ASCII-only | Renderer fixture tests | TM-01 |
| C-DX-11 | `--debug` writes to stderr only, through the same redaction as C-BE-22 | Unit: a debug run prints no token | TM-18 |
| C-DX-12 | No environment variable or flag silently disables the hooks; any "off" switch is reported to the server as a hook state change; `baton doctor` reports disabled host hooks and git hook commands overridden in repository config | e2e AB-34 | TM-05 |
| C-DX-13 | TLS verification always on; a custom CA through the standard environment variables only; no insecure flag in release builds | Unit: an untrusted certificate fails | TM-02 |
| C-DX-14 | SDK helpers (Claude Agent SDK, OpenAI Agents SDK) take tokens from the environment or the credential store, never log them, and use the same server endpoints and answers as the CLI hooks | Unit with a fake transport capturing logs | TM-18 |
| C-DX-15 | `baton journal verify --sink <url>` verifies a chain export offline against the sink's checkpoints with read-only sink credentials, independently of the server | e2e AB-56 | TM-06 |
| C-DX-16 | The CLI's confirmation flow (D169): on 403 `person-confirmation-required` it prints baton's summary next to the console link, polls `getPersonConfirmation` at the given interval, sends the same request once with the same `Idempotency-Key` and `X-Baton-Confirmation`, exits 2 on decline or expiry, and declines on Ctrl-C; it never approves and never sends the header with another credential | Unit with a fake transport: the retry reuses the key and body; Ctrl-C sends the decline; the summary is printed as received | TM-28 |

## Frontend engineer (Trinity)

Console and MCP App board.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-FE-01 | No `innerHTML`, `[innerHTML]` with untrusted values or `bypassSecurityTrust*`; markdown rendered to a sanitized subset (no raw HTML, links only `https:` and `mailto:`, `rel="noopener noreferrer"`); CSP `default-src 'self'`, no `unsafe-inline` scripts, `require-trusted-types-for 'script'` | Component tests with AB-64 payloads; a lint rule forbids the bypass APIs; e2e AB-64 | TM-22 |
| C-FE-02 | `frame-ancestors 'none'` on every console route (with the Backend engineer's headers) | e2e AB-64 | TM-22 |
| C-FE-03 | The device approval page asks for a fresh sign-in, shows requester and approver context with the mismatch warning, and offers deny as the first action | e2e AB-15 | TM-04 |
| C-FE-04 | The MCP App renders other people's text as text nodes with `<bdi>`, and sends the model only the server's framed text | Bridge harness test with AB-02 and AB-03 payloads | TM-01 |
| C-FE-05 | Builds from `npm ci` with the lockfile; install scripts disabled except an allowlist; no CDN or external origin at run time; the MCP App stays one self-contained file under its CSP | CI size and CSP check; `npm audit signatures` | TM-17 |
| C-FE-06 | No token or personal data in `localStorage`, `sessionStorage` or IndexedDB; the console relies on the cookie | Component test of storage after sign-in | TM-02 |
| C-FE-07 | The `/confirm/<pcf_ id>` page (D169): shows the device, the time and baton's summary as text, never text the requester chose; says when other confirmations of the member are pending; Decline is one click; Approve sends the CSRF header from the console session only; expired, used and declined states show no action; `frame-ancestors 'none'` (C-FE-02) | Component tests per state; e2e: an approval without the CSRF header is refused | TM-28, TM-22 |

## Migration engineer (The Trainman)

devkit importer and import API appliers.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-MG-01 | The `import` scope is granted to admins only; the server re-verifies the devkit audit chain from the records it receives; every imported entry carries trust `imported` and the importing member as attribution, the original actor as an unverified string | Contract test AB-65 | TM-24 |
| C-MG-02 | The identity map is shown to an admin and approved before a non-dry-run import; changes to it are journaled | Contract test AB-65 | TM-24 |
| C-MG-03 | 500 records per batch, one open import per organization, secret scanning on client and server with redaction (R32.10) | Contract tests at each limit; a seeded secret is redacted on both sides | TM-24 |

## CI, release and deployment: Release engineer (Link)

Root tool configuration, `.github/`, `deploy/{docker,compose}`, `tools/`. The SRE (Niobe) runs the deployment
pieces; the Security engineer approves pipelines and infrastructure.

| Id | Requirement | Proof | Threats |
| --- | --- | --- | --- |
| C-CI-01 | `uv sync --locked` in every job; a check fails when the `pyfly` tag `v26.11.08` no longer points at the commit in `uv.lock`, or when `pyfly` resolves from PyPI | The check run against a fork with a moved tag (AB-70) | TM-17 |
| C-CI-02 | PyPI trusted publishing with attestations from a protected environment with required reviewers; the five `firefly-baton-*` names reserved before announcing; each release publishes a hashed requirements file for the CLI, and the install guide pins the version | Release dry run; `pip install --require-hashes` with a tampered hash fails (AB-70) | TM-17 |
| C-CI-03 | Plugin marketplaces pin a commit SHA; the plugin repository has branch protection and required review | Marketplace lint in CI | TM-17 |
| C-CI-04 | Semgrep rules: SQL built with f-strings, `%` or `.format()`; `SET LOCAL` from strings; `bypassSecurityTrust*`; `innerHTML`; logging of `Authorization`. A gitleaks rule for the `btn_` format. Both in CI and in `dev sec scan` | Each rule has a positive and a negative fixture | TM-07, TM-18, TM-22 |
| C-CI-05 | Actions pinned by SHA with a version comment; `permissions: contents: read` by default and per job; no `pull_request_target`; `persist-credentials: false`; zizmor clean; CLI tools as locked dev dependencies instead of `npx --yes`; `npm ci` with install scripts allowlisted | `dev ci audit` and zizmor in CI; a step check for `npx --yes` | TM-17 |
| C-CI-06 | The weekly host capture job runs with no secrets and `contents: read`; a separate job with `issues: write` consumes only its validated artifact | Workflow review against the github-actions-hardening checklist | TM-17 |
| C-CI-07 | Images pinned by digest (server base, Keycloak 26.8.2 or later, PostgreSQL 17); non-root; read-only root file system; health check; SBOM (`syft`) and `cosign` signatures; Trivy with no HIGH or CRITICAL findings | Release pipeline gates | TM-17 |
| C-CI-08 | Checkpoint sink (D38): an S3-compatible bucket in a separate account with object lock in compliance mode and retention at least the journal's; the server's credential can put objects only (no delete, no retention or lifecycle change); auditors get read-only credentials | Infrastructure test: delete and overwrite with the server's credential fail (AB-57) | TM-06 |
| C-CI-09 | `dev sec scan` in CI on every pull request and before each release, with every finding fixed or dispositioned; Dependabot grouped weekly, security updates at once | CI job | TM-17 |
| C-CI-10 | Public exposure (D36): only baton's `/v1`, `/mcp`, `/auth`, `/device`, the console and the well-known documents, and Keycloak's realm endpoints are public; Keycloak's admin console and metrics endpoints are not; TLS 1.2 or later with HSTS at the proxy | Deployment smoke test from outside the network | TM-03, TM-26 |

## QA engineer (Mouse)

Own the [abuse cases](abuse-cases.md) marked `e2e`: one scenario per case under `e2e/scenarios/security/`, named
for the case id, on the platforms each case names. A case passes only when its full expected result holds. Report
cases whose control is pending as skipped with the decision id, never as passed.

See also: [threat-model.md](threat-model.md), [abuse-cases.md](abuse-cases.md), [AGENTS.md](../../AGENTS.md).
