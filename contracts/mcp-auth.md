# MCP authorization: OAuth 2.1 for connectors, Keycloak as the authorization server

How claude.ai, Claude Desktop, ChatGPT, Claude Code, Codex, VS Code and API clients authenticate to baton's MCP
server (R11.4, R38.2 to R38.4, R38.13). Decision: [ADR 0009](../docs/adr/0009-identity-tokens-and-authentication.md)
(OQ-30). Implementer: Security engineer (The Keymaker), the `mcp-oauth` step, with the AI engineer (Rama-Kandra) for
the MCP middleware.

## Roles

| Role | Who |
| --- | --- |
| Protected resource | baton's MCP endpoint, canonical URI `https://<baton host>/mcp` (the `resource`), and the full tool set for chat hosts, `https://<baton host>/mcp/all` (D209) |
| Authorization server | The organization's Keycloak realm (26.8.2 or later), `https://<keycloak>/realms/<realm>` |
| Clients | claude.ai and Claude Desktop connectors, the ChatGPT app, Claude Code, Codex, VS Code; API callers with baton tokens |

baton never issues OAuth tokens for MCP and never passes a token on to another service.

**Who signs the person in (ADR 0049, R61.11).** The realm holds no people and no organization settings: its one
identity provider, `baton`, is baton's broker (`<public url>/auth/broker`), and the Identity Provider Redirector is
the first step of its browser flow, so every connector sign-in reaches baton, which signs the person in exactly as
the console does: through the organization's provider when it is on (routed by email, the chooser for deployment
provider sign-ins), with a live console session used as it is. A connector of a member of an Entra ID organization
therefore signs in at Entra ID, and the connector's address stays one per deployment.

## Discovery

`GET /.well-known/oauth-protected-resource/mcp` (and the same document at `/.well-known/oauth-protected-resource`),
RFC 9728, public, cacheable for an hour. The full tool set for chat hosts lives at `/mcp/all` (D209), with its own
document at `GET /.well-known/oauth-protected-resource/mcp/all` whose `resource` is `https://<baton host>/mcp/all`.
All three are operations of [openapi.yaml](openapi.yaml) (`getMcpProtectedResourceMetadata`,
`getProtectedResourceMetadata`, `getMcpFullSetProtectedResourceMetadata`, roles `public`), so the authentication
filter's public list names exactly these three paths and no other `/.well-known/` path:

```json
{
  "resource": "https://baton.example.org/mcp",
  "authorization_servers": ["https://id.example.org/realms/firefly"],
  "scopes_supported": ["baton.read", "baton.claims", "baton.work", "baton.ledger", "baton.handoffs", "baton.inbox", "offline_access"],
  "bearer_methods_supported": ["header"],
  "resource_name": "firefly baton",
  "resource_documentation": "https://help.example.org/baton/connectors"
}
```

`resource_documentation` is there only when `baton.mcp.oauth.documentation-url` names a page about connecting a chat
host; unset, the document leaves it out (RFC 9728 makes it optional), so it never names a page baton does not serve.

Keycloak serves the authorization server metadata (`/.well-known/oauth-authorization-server` and OpenID discovery
under the realm).

## Challenges

| Case | Answer |
| --- | --- |
| No token, malformed, wrong issuer, wrong audience, unknown or inactive member | `401` with `WWW-Authenticate: Bearer resource_metadata="https://baton.example.org/.well-known/oauth-protected-resource/mcp", scope="baton.read baton.claims"` |
| Expired or revoked token (OQ-48) | the same `401`, adding `error="invalid_token", error_description="Your baton sign-in ended. Open baton in your chat app's connector settings and connect again. Your records in baton are kept."`, the only place a host can show baton's words once every call answers 401; the release check (R38.16) records what each host shows |
| A baton session token whose session has ended (ADR 0037 decision 3) | `409` with problem `session-ended` (**The session has ended; start a new one.**) and no `WWW-Authenticate`: signing in again does not renew it; the client starts a new session and calls with that session's token. Any other revocation of a baton token answers the `401` above |
| A baton session token whose session has host_kind `direct`, the person's own console or CLI session (ADR 0017, D728) | `403` with problem `forbidden` (RFC 9457, `application/problem+json`), detail **A direct session is the person's own, not an agent's: update the baton CLI and restart the agent, so it starts its own session.**, and no `WWW-Authenticate`: signing in again does not help, and a challenge would start a sign-in the coding hosts do not use. Checked after the `401` cases and the `409` `session-ended`, on every request (initialize, discovery and tool calls). Deny-only: it touches no session and journals nothing, and REST with the same token is unchanged |
| Valid token without the scope a tool needs | `403` with `WWW-Authenticate: Bearer error="insufficient_scope", scope="baton.claims", resource_metadata="…"` |
| Surface family switched off for the organization (D31) | a tool error with problem `surface-disabled` naming the surface (403 at the HTTP level for initialize and discovery calls); to an active member's own or delegated credential that the sign-in window does not suspend, also `organization` and `contact`, whom to ask as the organization's `surface_contact` says (nobody by default, D521), never a member id or an email; a service token gets the plain problem |

At `/mcp/all` every challenge names that resource's own document,
`https://baton.example.org/.well-known/oauth-protected-resource/mcp/all`, so a client derives the right resource from
the connector URL it was given. A token obtained for either resource works at both: baton accepts an `aud` that holds
either URI (Token validation below), and the `baton-mcp` audience mapper sets `/mcp`, so a connector added at
`/mcp/all` needs no other realm setting. Which tools each path lists is [mcp.md](mcp.md#tool-profiles).

pyfly's transport emits a bare `Bearer` challenge; baton's middleware in front of it produces the challenges above
(D20) until pyfly adds the parameters.

## Scopes

| OAuth scope | baton scopes | Tools it allows |
| --- | --- | --- |
| `baton.read` | `read` | every read-only tool |
| `baton.claims` | `claims` | `baton_session`, `baton_claim`, `baton_renew`, `baton_release`, `baton_session_end` |
| `baton.work` | `work`, `plans` | `baton_task_*`, `baton_plan_new`, `baton_status_post`, `baton_lesson_record`, `baton_playbook_start`, `baton_step`, `baton_corpus_add`, `baton_agent_set` |
| `baton.ledger` | `ledger` | `baton_activity_*`, `baton_result_*`, `baton_finding_record`, `baton_citation_check` |
| `baton.handoffs` | `handoffs` | `baton_handoff`, `baton_handoff_respond` |
| `baton.inbox` | `inbox` | `baton_ask`, `baton_answer`, `baton_step_approve`, `baton_request_handoff` |

Connectors request every scope by default (the person consents once). Effective rights are still the member's
organization and project roles (R17.5).

Keycloak shows its consent screen to every dynamically registered connector and, of the pre-registered clients, to
those whose redirect is a web page: `baton-claude` and `baton-vscode` (`https://vscode.dev/redirect`), so a sign-in
link someone else sent never completes silently through a live console session (D486). `baton-claude-code` and
`baton-codex` redirect only to the loopback of the person's own machine and show none.

## Token validation

On every request: a JWT signed by the realm (RS256 or ES256) through pyfly's bounded JWKS validation; `iss` equal to
`baton.mcp.oauth.issuer`, which has no fallback (`baton.oidc.issuer` names the deployment provider the console signs
in at, never the connectors' realm); `aud` contains one of the two canonical resource URIs, `/mcp` or `/mcp/all`, and nothing with a query counts as either (RFC 8707 resources carry no query); `exp` and `nbf` with 30 seconds of leeway; `azp`
is a known client (pre-registered or registered through the dynamic registration policy below); the claim
`baton_member` (the member id the broker's ID token named, imported by the realm into the brokered user's
attribute of that name with sync mode force and mapped by the `baton-mcp` scope) names an active member, whose
organization the call acts in (2-second cache, evicted on member deactivation); a token without it is refused.
While the member's organization has its provider on and the member holds an identity at it, a token whose
`auth_time` is older than the organization's suspension window is refused with the same 401 as an expired one
(R61.10, ADR 0049 decision 10). The first call of a
client creates the member's `connector` device for that client and the agent `mcp:<host>` (R38.6), where `<host>`
comes from the client: `claude-ai` (also used by Claude Desktop), `chatgpt`, `claude-code`, `codex`, `vscode`,
`other`.

**Revocation watermark (C-SE-04, TM-13).** Revoking a connector in the console sets a watermark per (member, client), and
deactivating the member sets one for each OAuth client of that member: a JWT whose `auth_time` is before it is refused
with 401 even though Keycloak would still refresh it, and no connector device is re-created for it. baton also asks
Keycloak to revoke the member's offline sessions for that client through its admin client `baton-resource`, which
holds three roles of the baton realm and no other: `view-clients`, `manage-users` (to revoke a member's offline
sessions) and `manage-clients` (to delete unused registered clients); no `manage-realm`, no `impersonation`, no role
of another realm (D153). Each revocation and each deletion is journaled as `operation.reported` of kind
`connector_sessions_revoked`, `connector_sessions_not_revoked` (Keycloak refused or was unreachable; baton retries
and the watermark still holds) or `registered_client_deleted`, with the client id as target, attributed to
`system` (D154, [events.md](events.md#organization-chain-identity-and-administration)). Viewing clients is how baton learns the vendor of a dynamically registered client: its id says
nothing, so baton reads the client's redirect URIs once at its first call to set the connector host and surface. A new sign-in at the vendor
(a new `auth_time`) is needed to connect again.

baton session, device, delegated and connector tokens (`btn_…`) are also accepted at `/mcp` (header helpers
of the Claude Code and Codex plugins print session tokens; connector header tokens of claude.ai; operator tokens of
the Claude API and the OpenAI Responses API). Runner tokens join them later, with the runner exchange; v1 issues none
(ADR 0041). Admin tokens are not accepted at `/mcp`, and no token or JWT accepted
here ever carries the `admin` scope ([ADR 0024](../docs/adr/0024-agent-held-tokens-and-step-up.md)).

**Device tokens and person-only writes (D169).** A device token counts as its person outside `/mcp` only with a
person confirmation for a write that a token an agent holds could not make (changing another person's work, a
plan's work or settings, a distribution, a take answer, a project, a milestone, a board limit, a capacity, a
capability or an away period): the CLI opens the confirmation in the console and sends the request again with
`X-Baton-Confirmation` ([hooks.md](hooks.md#cli-commands-of-plans-the-board-projects-and-teams),
[ADR 0047](../docs/adr/0047-places-person-confirmations-and-chain-breaks.md)). At `/mcp`, whoever calls is an agent:
a device token there never counts as the person for such a write, and the tool answers `person-required`. The three
destructive chat tools of ADR 0044 still count as the person only from the person's own chat or Cowork session.

**Claude Desktop (D170).** Claude Desktop stays a confirmed chat host for those three tools and for
`baton_step_approve`, although it may keep its OAuth tokens where another process of the same user can read them:
the team works there. A process that takes such a token can call those tools without the host's confirmation; it
reaches only `/mcp` and the scopes the person consented to, never `admin`, and revoking the connector in the console
ends it within 5 seconds. The risk is accepted in
[ADR 0043](../docs/adr/0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md) and the
[threat model](../docs/security/threat-model.md#accepted-residual-risks).

**The vendor path (the Security engineer's re-check, finding 3).** baton tells a chat host from a coding host by the
credential and the client's name: an OAuth grant to a chat connector, or a client that calls itself claude.ai,
Claude or ChatGPT, is a chat host. A chat host lists the core set, and its calls count as the person's own for the
three destructive tools of ADR 0044 and `baton_step_approve`, because the chat host asks the person first. A coding
host that uses the signed-in Claude account's connectors (Claude Code, which can load the connectors of the
account it signs in with) asks no person before such a call, so it must never reach baton with the chat connector's
grant and a chat client name. Whether the vendor's path keeps them apart cannot be tested without real accounts: the
developer runs the vendor path check (the section of that name, anchor `vendor-path-check`, in the
[connector release check](../docs/security/connector-release-check.md), which the Security engineer writes) on their
own Claude account before the release, and its result is recorded there. A coding host that reaches baton with its own
client name, or through the plugins' header helper, is an agent host and changes nothing here.

## Connector header tokens (D45, TM-15)

Under R40, a Claude member can add the connector with a fixed bearer header instead of OAuth. The token is made for
that one use:

| Property | Rule |
| --- | --- |
| Issue | The member in the console (`createConnectorToken`), for themself only; shown once |
| Kind and form | `connector`, `btn_con_<43 base62>_<6 check>` |
| Lifetime | 30 days, no sliding, no rotation; 7 days before the end the member gets an inbox item (kind `notice`) and the console marks the connector's row; the member issues a new one |
| Device | Bound to one `connector` device created with it (`connector_host` `claude-ai`), whose name the member chooses; revoking the device revokes the token |
| Scopes | Chosen at issue from `read`, `claims`, `work`, `plans`, `ledger`, `handoffs`, `inbox`, `journal:read`; never `admin`, `import` or `journal:export` |
| Surface | Accepted only while the organization's Claude connectors surface is on, at issue and at every call (403 `surface-disabled`) |
| Attribution | Agent `mcp:claude-ai`, trust `mcp_connector`, source **reported**, as an OAuth connector |

OAuth stays the documented default; the header token is the fallback for a member whose sign-in through the vendor
fails.

## Client registration per host (OQ-30)

| Host | Registration | Client id and type | Redirect URIs | Surface family |
| --- | --- | --- | --- | --- |
| claude.ai (web, mobile), Claude Desktop chat and Cowork | Keycloak dynamic client registration per member (RFC 7591, anonymous) restricted by the policies below (D48); fallback: the pre-registered `baton-claude`, entered by the member in their connector's advanced settings; or a connector header token ([Connector header tokens](#connector-header-tokens-d45-tm-15), [ADR 0023](../docs/adr/0023-individual-plans-only.md)) | assigned at registration, public, PKCE S256; `baton-claude` is a **public** client with PKCE S256 and exact redirect URIs: its secret, if the vendor's form asks for one, is published in the guide and never relied on | `https://claude.ai/api/mcp/auth_callback`, `https://claude.com/api/mcp/auth_callback` | `claude_connectors` |
| ChatGPT app (best effort on Plus and Pro, [ADR 0023](../docs/adr/0023-individual-plans-only.md)) | Keycloak dynamic client registration (RFC 7591, anonymous) restricted by client registration policies | assigned at registration, public, PKCE S256 | `https://chatgpt.com/connector_platform_oauth_redirect` (and `https://chat.openai.com/…` while ChatGPT still uses it) | `chatgpt_app` |
| Claude Code, when a person adds the server by hand | Pre-registered public client, `claude mcp add --transport http … --client-id baton-claude-code --callback-port 33418` | `baton-claude-code`, public | `http://localhost:33418/callback` | local |
| Codex | Not through `codex mcp login` in v1: Codex (0.177) has no option to name a pre-registered client, and dynamic registration accepts only the chat hosts' redirect URIs; Codex reaches baton through the plugin's header helper (the row below). The pre-registered `baton-codex` client stays in the realm for a Codex release that can name it | `baton-codex`, public | loopback `http://127.0.0.1/*` | local |
| VS Code (Copilot agent mode) | Pre-registered public client in `.vscode/mcp.json` (`oauth.clientId`) | `baton-vscode`, public | `https://vscode.dev/redirect`, loopback | local |
| Claude Code and Codex through the plugins | No OAuth: the header helper prints a baton session token for the login origin only (C-DX-04): the hook session's, else the host's own session that the helper starts (host_kind `claude-code` or `codex`), never the person's direct session ([packaging.md](packaging.md), D728) | — | — | local |
| Claude API MCP connector, OpenAI Responses API, Agents SDK | Operator-supplied baton service or delegated token | — | — | `api_tokens` |

Dynamic registration policies (Keycloak "anonymous" client registration policies): Trusted Hosts (redirect URIs and
client URIs only on `chatgpt.com`, `chat.openai.com`, `claude.ai` and `claude.com`, host sending verification on;
C-SE-01, D48; the vendors register from egress addresses that may not resolve to those hosts, so the release spike
checks it, and if it refuses their registrations, host sending verification goes off and the redirect host check
with the 24-hour cleanup remain; a registered client is unused, and deleted by the cleanup, when it has no active
connector device and no session for 24 hours), Allowed Client Scopes (the `baton.*` scopes and `offline_access` only), Full Scope Disabled, Consent
Required, Max Clients sized at 5 per member (1,000 for 200 members) with an alert at 80 %, Allowed Protocol Mapper
Types with an empty list (a registered client adds no protocol mapper of any type, not even an audience mapper: the
`baton-mcp` scope already sets the audience, [ADR 0042](../docs/adr/0042-role-scoped-writes-self-service-and-version-usage.md)),
and no client credentials grant. The same empty list applies to the authenticated subtype, so a client cannot add a
mapper later with its registration access token, and the realm leaves the attribute
`allowedProtocolMapperTypesForClientAdministrators` unset (Keycloak 26.8 allows only the types in both the policy
and that attribute). Registration of any other redirect host is
refused. A job deletes dynamically registered clients with no successful sign-in within 24 hours (C-SE-06). The
consent screen names the vendor and says "Continue only if you started this from your own account" (C-SE-05); the
first call of a new connector sends the member a notice with a revoke link.

Client ID Metadata Documents (MCP 2026-07-28's preferred registration) wait until Keycloak's support leaves
experimental status; ChatGPT's documents are rejected by Keycloak today (hosts research). **Fallback if the
ChatGPT spike fails:** a baton-hosted authorization front that accepts ChatGPT's client metadata document URL as the
client id, validates the document (HTTPS, redirect host `chatgpt.com`), and maps it to a pre-registered Keycloak
client; designed only if needed.

**Proof before the release check (R38.16):** the `mcp-oauth` step runs a spike with the developer's own ChatGPT Plus or
Pro account and their own Claude account (individual plans, [ADR 0023](../docs/adr/0023-individual-plans-only.md)) (sign-in, one tool call, a claim seen on the console board) and
records the result; it needs the developer's accounts (overview, Decisions needed 4).

## Keycloak realm settings (delivered as `deploy/keycloak/realm-baton.json`)

- Client scope `baton-mcp` with an **audience mapper** that adds the canonical resource URI to `aud` (RFC 8707
  resource indicators are experimental in Keycloak, so the audience is set by the mapper, not by the `resource`
  parameter the clients send), and the `baton.*` optional scopes.
  It is the only place an audience mapper exists: no client, registered or pre-registered, carries a mapper of its
  own.
- PKCE method S256 required on every client that uses the authorization code flow.
- Access token lifespan 10 minutes; refresh tokens rotate; offline access allowed for connectors; SSO session idle
  8 hours.
- The identity provider `baton` (OpenID Connect, client `baton-broker` with its secret; with `baton.mcp.oauth.enabled`
  the server does not start without the `baton.broker` settings (client secret, redirect URI, signing keys and the
  active key), so a connector never meets a broker that cannot sign; discovery at
  `<public url>/auth/broker/.well-known/openid-configuration`, PKCE S256, signature validation through the broker's
  JWKS, user info off), the Identity Provider Redirector with `baton` as the default provider at the top of the
  browser flow, no username and password form, a first broker login flow that creates the user from `sub` with no
  profile review and no linking by email, an identity provider mapper that imports `sub` into the user attribute
  `baton_member` (sync mode force), the user profile making `baton_member` admin-only, and a `baton-mcp` scope
  mapper that adds `baton_member` to access tokens (ADR 0049 decision 13).
- The console no longer signs in at this realm: it signs in at the deployment provider (`baton.oidc`) or the
  organization's provider directly, so `baton-console` and the `baton-groups` scope leave the realm.
- Brute-force detection on; Keycloak 26.8.2 or later (device grant fixes; baton hosts its own device flow, but the
  realm is shared).

## firefly id

firefly id may replace Keycloak as the authorization server once it passes these checks: authorization server
metadata, PKCE S256, an audience the resource can require, dynamic registration with redirect host policies (or
pre-registered clients for each host above), refresh rotation. Until then it serves console sign-in only
(overview, Decisions needed 2).

## Tests

- Unit: challenge headers for each 401 and 403 case; audience, issuer, expiry and `azp` checks; scope to tool
  mapping; surface family of each client.
- Integration (Keycloak in Testcontainers): authorization code with PKCE for a pre-registered public client; dynamic
  registration accepted for `chatgpt.com` and `claude.ai` redirects and refused for any other; a registration or an
  update through the registration access token that carries any protocol mapper (the audience mapper included) is
  refused, and a client registered without one gets tokens whose `aud` holds the MCP resource URI and that carry
  `sub`, `azp` and `auth_time`; a token for another
  audience is refused; member deactivation makes the next call answer 401 within 5 seconds; after a connector
  revocation, a refreshed JWT with the old `auth_time` answers 401 (AB-23); a connector token answers 403
  `surface-disabled` once the Claude connectors surface is off, and carries no scope beyond those chosen (AB-25).
- Release check: the real-surface spike above.

## Changelog

### 2026-12-24: runner tokens are later

- **Changed:** the tokens `/mcp` accepts name no runner token for v1: the runner token exchange is later, once individual
  plans only (R38.19) is lifted (R38.17, R38.22, ADR 0041).

### 2026-12-24: a direct session's token at /mcp

- **Added:** a baton session token whose session has host_kind `direct` answers HTTP `403` `forbidden` at `/mcp` and
  `/mcp/all`, with no challenge header; an MCP host acts in its own session, which the header helper starts (D728,
  ADR 0017).

### 2026-12-23: consent for local tools

- **Added:** which pre-registered clients show Keycloak's consent screen (D486).

### 2026-12-22: an ended session's token

- **Added:** a baton session token whose session has ended answers HTTP `409` `session-ended` at `/mcp` and `/mcp/all`,
  as on every REST operation (ADR 0037 decision 3, contracts/openapi.yaml, Authentication), with no challenge header.

### 2026-12-22: the realm federates to baton

- **Changed:** the realm holds no people; its one identity provider is baton's broker, so connector sign-ins reach
  each organization's provider (R61.11, ADR 0049); baton resolves the member from the `baton_member` claim, not from
  `sub`; a member past the organization's suspension window is refused (R61.10).
- **Removed:** `baton-console` and the `baton-groups` scope from the realm.

### 2026-12-22: the full tool set's resource, the vendor path

- **Added:** `/mcp/all` is a second protected resource with its own metadata document; its challenges name that
  document, and a token for either resource works at both (D209).
- **Added:** `baton_plan_new` under `baton.work` (D241).
- **Added:** the vendor path rule: a coding host that uses the signed-in Claude account's connectors must never reach
  baton with the chat connector's grant and a chat client name; the developer runs the check on real accounts before
  the release (the Security engineer's contract change 14).

### 2026-12-21: device tokens and Claude Desktop

- **Added:** a device token's person-only writes need a person confirmation from the console, and never count as the
  person at `/mcp` (D169, ADR 0047); Claude Desktop stays a confirmed chat host with its token storage risk accepted
  (D170).

### 2026-12-21: the connector cleanup's roles

- **Changed:** `baton-resource` holds three roles, `view-clients`, `manage-users` and `manage-clients` (D153);
  deactivation sets the watermark of each of the member's OAuth clients; an unused registered client has no active
  connector device and no session for 24 hours; the revocations and deletions are journaled (D154,
  [ADR 0046](../docs/adr/0046-fields-the-console-reads-and-connector-cleanup.md)).

### 2026-12-21: step approvals the host confirms

- **Added:** `baton_step_approve` under `baton.inbox` (ADR 0043).

### 2026-12-21: contract gaps from the builders

- **Changed:** registered clients may add no protocol mappers at all; the audience comes only from the `baton-mcp`
  scope (ADR 0042).
- **Added:** the two discovery documents are operations of openapi.yaml, so the public list matches them exactly.
- **Changed:** the admin client also views clients, to learn a registered client's vendor from its redirect URIs;
  host sending verification is checked by the release spike, with its fallback.
- **Added:** `baton_corpus_add` and `baton_agent_set` under `baton.work`.

### 2026-12-21: console flows

- **Changed:** the connector token's end is announced by an inbox item 7 days before, not only in the console (D62).

### 2026-12-21: threat model review

- **Changed:** Claude connectors register per member through dynamic registration with Trusted Hosts extended to
  `claude.ai` and `claude.com`; `baton-claude` is a public fallback client (D48, C-SE-01).
- **Added:** connector header tokens (D45), the revocation watermark (C-SE-04), registration cleanup and the consent
  text (C-SE-05, C-SE-06); no token accepted at `/mcp` carries `admin` ([ADR 0024](../docs/adr/0024-agent-held-tokens-and-step-up.md)).
