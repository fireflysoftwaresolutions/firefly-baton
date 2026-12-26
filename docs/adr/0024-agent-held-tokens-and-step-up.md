# ADR 0024: Tokens agents hold never carry admin; connector header tokens; rotation reuse; replay re-issues

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Security engineer (The Keymaker); approval: the tech
  lead (Morpheus)
- **Applies:** D45 (TM-15), D48, D54 (DB-5), the threat model's controls C-BE-08, C-BE-10, C-BE-11, C-SE-01, C-SE-04
  and C-DB-05
- **Amends:** [ADR 0009](0009-identity-tokens-and-authentication.md), [ADR 0014](0014-api-versioning-concurrency-idempotency.md),
  [ADR 0023](0023-individual-plans-only.md)

## Context

The threat model ([docs/security/threat-model.md](../security/threat-model.md)) ranks device token theft by
same-user code second (TM-02): an agent's shell can read the OS credential store without a prompt, and DPoP is next
release. Under R40 every member adds the Claude connector to a personal account, either through OAuth or with a
fixed bearer token the vendor stores (TM-15), and anyone with a vendor account can register a client (TM-03).
ADR 0009 let `admin` be a scope of any token, gave runner tokens 30 days, and named `baton-claude` a confidential
client whose secret every member would type. The data design review found that the idempotency store kept the first
answer of token-issuing calls, token secret included (C-DB-05); without the secret, a replay has nothing to return.

Forces: an agent acting as its member must not reach organization-wide operations; tokens stored outside baton
must be narrow and short; a retry after a timeout must still give the client a working token; nothing secret may
sit in the database or its backups.

## Decision

1. **No `admin` on tokens agents hold.** Device, session, connector, runner, delegated, and service tokens never
   carry `admin` (C-BE-08). Privileged operations (organization settings, surface switches, roles, member removal,
   revocation of others' devices and tokens, service accounts and their tokens, delegations of others, runner
   environments, policy defaults, data request approval and erasure) need either the console session with an OIDC
   sign-in under 15 minutes old (`console_sessions.auth_time`; the console asks for a fresh sign-in with `max_age`),
   or an **admin token**: `baton login --admin` runs the device flow with `purpose = admin`, only an admin who
   signed in within 15 minutes can approve it, and the CLI receives a token of kind `admin` (`btn_adm_…`), scopes
   `admin`, `read` and `import` (amended by D255), one hour, no rotation, bound to the already registered device. Admin tokens are not accepted
   at `/mcp`.
2. **Connector header tokens (D45).** A member issues, in the console, a token of kind `connector` (`btn_con_…`)
   for their own Claude connector: 30 days, no rotation, bound to one `connector` device created with it, scopes
   chosen at issue from `read`, `claims`, `work`, `plans`, `ledger`, `handoffs`, `inbox` and `journal:read`, never
   `admin`, `import` or `journal:export`, accepted only while the Claude connectors surface is on
   (`createConnectorToken`, [mcp-auth.md](../../contracts/mcp-auth.md#connector-header-tokens-d45-tm-15)). OAuth
   stays the documented default.
3. **Per-user registration for Claude (D48).** claude.ai and Claude Desktop register through Keycloak's anonymous
   dynamic registration, whose Trusted Hosts policy now includes `claude.ai` and `claude.com`; `baton-claude` stays
   as a fallback **public** client with PKCE S256 and exact redirect URIs, and its secret is never relied on
   (C-SE-01).
4. **Revocation watermark (C-SE-04).** Revoking a connector, or deactivating the member, records a watermark per
   member and OAuth client (`connector_revocations`); a JWT whose `auth_time` precedes it is refused and no
   connector device is re-created. baton also revokes the member's Keycloak offline sessions for that client.
5. **Rotation reuse detection (C-BE-11).** Every token records its family (`tokens.family_id`). A rotated device
   token presented after its 10-minute grace, or a second rotation of the same parent under another idempotency
   key, revokes the whole family with reason `compromised` and ends the device's sessions.
6. **Runner tokens last 12 hours** (C-BE-10), not 30 days; the exchange accepts each workload token's `jti` once
   (`runner_token_uses`) and maps `sub` only through explicit per-member subjects (`runner_member_subjects`).
7. **A replay of a token-issuing call re-issues (D54).** The idempotency store keeps the answer without the secret.
   A replay of `startSession`, `createServiceAccountToken`, `createDelegatedToken`, `createConnectorToken` or
   `rotateToken` with the same key and body revokes the token issued under the key (reason `reissued`), issues a new
   one with the same properties, answers in the first answer's shape with `Idempotency-Replayed: true`, and
   journals `token.rotated` with reason `idempotent_replay`. For `rotateToken` this holds only while the parent is
   in its grace; afterwards the parent is a reused rotated token (item 5).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. No `admin` on agent-held tokens, console or one-hour admin token for privileged work (chosen) | An admin types one more sign-in for privileged work; a stolen device token cannot change the organization | **Chosen** |
| B. `admin` allowed on device tokens, as before | Simplest for admins, but an injected agent or a stolen token acts as an admin for 90 days | Rejected (TM-16) |
| C. Header tokens as ordinary device tokens | No new kind, but a 90-day sliding token with every scope stored at a vendor | Rejected (TM-15) |
| D. OAuth only for Claude connectors (D45 option B) | One path, but no fallback when a member's vendor sign-in fails on an individual plan | Rejected (D45) |
| E. One shared `baton-claude` client and secret typed by every member (D48 option B) | No registration, but the secret is known to every member, so it is no secret | Rejected (D48) |
| F. A replay answers 409 and the client starts over (D54 option B) | Nothing to revoke, but a hook retry after a timeout loses its session token and starts a second session | Rejected (D54) |
| G. Store the token secret encrypted in the idempotency row | Exact replay, but a decryptable secret in the database and its backups for 24 hours | Rejected (C-DB-05) |

## Consequences

- Amended 2026-12-22 (D255): the admin token also carries `import`, because mapping devkit identities to other
  members needs both an admin with a recent sign-in (C-MG-02) and the `import` scope, and no other token the CLI
  holds has both. The CLI sends the admin token only for an import whose map names another member.

- Admins sign in again, or run `baton login --admin`, before privileged work; the console shows when its session
  needs a fresh sign-in.
- The token table gains the kinds `connector` and `admin`, `family_id`, `successor_token_id` and the reason
  `reissued`; the database refuses `admin` on any other kind ([data-model.md](../architecture/data-model.md)).
- A hook retry can revoke a token the first attempt issued but the client never received; the client keeps the
  newest. A replay by someone who holds the parent token and guesses the key revokes the legitimate successor: the
  member then has to log in again, and the journal shows `token.rotated` with `idempotent_replay`.
- DPoP (next release) remains the fix for token theft by same-user code; this record narrows what a stolen token
  can do and for how long.

> **Amended by [ADR 0049](0049-organization-sign-in-through-its-own-identity-provider.md)** (2026-12-22): a fresh
> sign-in goes to the provider of the console session (the organization's or the deployment's); changes to an
> organization's sign-in take the console session only, never an admin token.
