# ADR 0009: OIDC through a BFF for people, baton-hosted device login, baton-issued tokens, runner and delegated tokens

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); Security engineer (The Keymaker) reviews
- **Settles:** OQ-13 (with the product owner's move of proof of possession to the next release), OQ-30; applies D11, D30, D31

## Context

People sign in with OIDC; Keycloak and firefly id must work (R17.1). Devices, agents and sessions need scoped,
hashed, revocable tokens; a revoked token fails on every replica within 5 seconds (R17.2 to R17.4). The CLI must log
in on headless machines and over SSH (UC-1). firefly forge and agent bridge act for members (D11). MCP-only hosts
(claude.ai, Claude Desktop, ChatGPT) authenticate with OAuth 2.1 (R38). Cloud runners have no device login. The
attribution chain member → agent → device → session must live somewhere every surface shares.

## Decision

1. **People in the console: OIDC authorization code with PKCE through a backend for frontend.** The baton server is
   a confidential OIDC client (`baton-console`). `/auth/login` redirects to the provider, `/auth/callback` validates
   the ID token and creates a console session row; the browser holds only `__Host-baton_session` (opaque,
   `HttpOnly`, `Secure`, `SameSite=Lax`, 12 hours absolute, 8 hours idle with a warning 2 minutes before) and a CSRF
   cookie whose value must be echoed in `X-Baton-CSRF` on every mutating call. No provider token reaches the browser,
   and `EventSource` works with the cookie. Members are matched by provider issuer and subject; a first sign-in
   needs an invitation or the organization's configured provider group.
2. **Devices: baton hosts the RFC 8628 device authorization endpoints.** `baton login` calls
   `POST /v1/auth/device/code`, shows the user code and `https://<baton>/device`; the person signs in to the console,
   checks the request (device name proposed from the hostname, platform, IP country, time), names the device and
   approves; the CLI polls `POST /v1/auth/device/token` and receives a device token. Any OIDC provider with the
   authorization code flow works; no provider needs the device grant.
3. **baton-issued opaque tokens** for everything a device, agent, session, runner or integration holds:
   `btn_<kind>_<43 base62 characters of 32 random bytes>_<6-character CRC32 check>` (the check lets secret scanners
   recognize them). Kinds and lifetimes: `dev` device token (90 days, sliding, rotated on use at most daily with a
   10-minute overlap), `ses` session token (12 hours, one session and one device), `run` cloud runner token (30
   days), `del` delegated token (30 days), `svc` service account token (365 days at most). Only SHA-256 hashes are
   stored; a token is shown once. Validation reads the token row through a 2-second per-replica cache that a
   `NOTIFY baton_token_revoked` evicts, so a revocation holds everywhere in under 5 seconds.
4. **Token records follow RFC 8693 terms:** `subject` = the member (or the service account when nobody asked),
   `actor` = the agent or service account, nested prior actors in `actor_chain`, so a later move to standard token
   exchange changes the issuer, not the model.
5. **Authorization** = organization role ∩ project role ∩ token scopes, checked per operation; an agent's token
   never carries more than its member (R17.5). Scopes: `read`, `claims`, `work`, `plans`, `ledger`, `handoffs`,
   `inbox`, `journal:read`, `journal:export`, `import`, `admin`.
6. **Delegations (D11).** A member grants a service account (forge, agent bridge) a delegation for listed projects
   and scopes, at most 30 days; the service account exchanges it for `del` tokens whose subject is the member and
   whose actor is the service account. A delegation ends when the member is deactivated (EC-37).
7. **Cloud runners (R38.8, D30).** baton accepts a workload token only where the platform issues one (the session
   token of a Claude Code self-hosted environment, Codex cloud OIDC on Enterprise) and only from an environment an
   admin mapped to the organization (`runner_environments`: issuer, audience, JWKS, the claim that names the
   environment, the claim that names the member). The hook exchanges it at `POST /v1/auth/token` (RFC 8693 token
   exchange, `subject_token_type = urn:ietf:params:oauth:token-type:jwt`) for a `run` token bound to a `cloud`
   device of that environment and to the member the token names; its sessions carry trust `cloud_runner`. A cloud
   session without such a token has no baton credential for its hooks: the hook warns once ("this cloud session has
   no runner identity: edits are checked only when the agent calls baton") and the agent works through the member's
   connector (device `connector`, trust `mcp_connector`, source **reported**, enforcement capped at advise). Git
   hooks and fencing tokens still enforce wherever a credential exists.
8. **MCP OAuth (R38.2 to R38.4, OQ-30).** Keycloak is the authorization server for MCP connectors; baton is the
   resource server ([mcp-auth.md](../../contracts/mcp-auth.md)). Registration per host: claude.ai and Claude Desktop
   use a pre-registered confidential client (the connector's "own client" settings); ChatGPT uses Keycloak dynamic
   client registration restricted by a trusted-hosts policy to ChatGPT's redirect host, with a baton-hosted
   metadata-document front as the fallback if a real workspace fails; Claude Code, Codex and VS Code use
   pre-registered public clients with loopback redirects when a person adds the server by hand (the plugins use the
   header helper instead). The JWT's `iss` and `sub` map to a member; the agent is `mcp:<host>` (`mcp:claude-ai`,
   `mcp:chatgpt`); the device is the member's `connector` device for that client (R38.6). Hosts that take headers
   (Claude Code, Codex) use a baton session or device token through a header helper.
9. **Surface switches (R38.13, D31).** An organization admin turns each surface family on or off: Claude
   connectors, the ChatGPT app, and API and SDK tokens (service accounts, delegations, operator tokens), each off by
   default. A call through a family that is off answers 403 `surface-disabled` naming the surface and the
   organization. Local devices (CLI, hooks, plugins) and the console are always on.
10. **Proof of possession (OQ-13) next release.** v1 relies on short session tokens, device binding in the record,
   and revocation; `devices.public_key_jwk` and `tokens.cnf_jkt` exist and stay null.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Console: SPA holding provider tokens (PKCE public client) | No server session, but tokens in the browser and `EventSource` cannot send headers | Rejected for the BFF |
| Devices: the provider's device grant, then a token exchange at baton | Standard at the provider, but needs the feature at every provider (firefly id unknown), two flows, and Keycloak device grant fixes | Rejected for baton-hosted endpoints |
| Provider JWTs as hook and session tokens | No token store, but no per-session binding, revocation at the provider's pace, chain outside baton | Rejected |
| DPoP in v1 | Copied tokens useless, but a keychain key and a nonce round trip on every edit check against a 300 ms budget | Next release (product owner) |
| Personal access tokens for MCP-only hosts | Simple, but claude.ai and ChatGPT accept only OAuth | Rejected for those hosts |

## Consequences

- baton keeps a token table and a console session table; revocation is one row and one notification.
- The device approval page is part of the console (Frontend engineer) and of the threat model (phishing of user codes).
- Keycloak 26.8.2 or later is the reference provider; firefly id is supported for console sign-in once it passes the
  same OIDC checks, and for MCP connectors once it passes the checks of [mcp-auth.md](../../contracts/mcp-auth.md).

> **Amended by [ADR 0023](0023-individual-plans-only.md)** (2026-12-21): v1 runs on individual plans only; enterprise-only parts of this record (managed snippets, Claude Tag in Slack, organization connectors, Codex cloud OIDC runner identity) are not built in v1.
>
> **Amended by [ADR 0024](0024-agent-held-tokens-and-step-up.md)** (2026-12-21): `admin` is never a scope of device,
> session, connector, runner, delegated or service tokens (console step-up or a one-hour admin token instead); new
> kinds `connector` (D45) and `admin`; runner tokens last 12 hours, not 30 days; rotation reuse revokes the family;
> claude.ai and Claude Desktop register per member, `baton-claude` is a public fallback client (D48); a revocation
> watermark on `auth_time` holds connector revocations.
>
> **Amended by [ADR 0041](0041-runner-identity-leaves-v1.md)** (2026-12-21): the runner token exchange and runner environments are next release; cloud sessions use the connector token.
>
> **Amended by [ADR 0049](0049-organization-sign-in-through-its-own-identity-provider.md)** (2026-12-22): an
> organization may sign its people in through its own provider (Entra ID, Google Workspace or another OIDC
> provider), which baton calls directly; members link by issuer and the kind's subject (Entra `oid`) in
> `member_identities`; the Keycloak realm of the MCP connectors holds no people and federates to baton's broker.
>
> **Amended by [ADR 0047](0047-places-person-confirmations-and-chain-breaks.md)** (2026-12-25, C-BE-07, D1160): only
> the person grants a delegation and revokes the member's delegations, other tokens and devices: the console session,
> the admin token, or the device CLI with a person confirmation; a session, connector or delegated token answers 403
> `person-required`. A logout needs no confirmation: every token revokes itself at once (`revokeToken`), and the
> device token revokes the device it is bound to at once (`revokeDevice`); a session or connector token revokes no
> device, the one it is bound to included.
