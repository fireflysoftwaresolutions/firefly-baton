# MCP authorization: OAuth 2.1 for connectors, Keycloak as the authorization server

How claude.ai, Claude Desktop, ChatGPT, Claude Code, Codex, VS Code and API clients authenticate to baton's MCP
server (R11.4, R38.2 to R38.4, R38.13). Decision: [ADR 0009](../docs/adr/0009-identity-tokens-and-authentication.md)
(OQ-30). Implementer: Security engineer (The Keymaker), the `mcp-oauth` step, with the AI engineer (Rama-Kandra) for
the MCP middleware.

## Roles

| Role | Who |
| --- | --- |
| Protected resource | baton's MCP endpoint, canonical URI `https://<baton host>/mcp` (the `resource`) |
| Authorization server | The organization's Keycloak realm (26.8.2 or later), `https://<keycloak>/realms/<realm>` |
| Clients | claude.ai and Claude Desktop connectors, the ChatGPT app, Claude Code, Codex, VS Code; API callers with baton tokens |

baton never issues OAuth tokens for MCP and never passes a token on to another service.

## Discovery

`GET /.well-known/oauth-protected-resource/mcp` (and the same document at `/.well-known/oauth-protected-resource`),
RFC 9728, public, cacheable for an hour:

```json
{
  "resource": "https://baton.example.org/mcp",
  "authorization_servers": ["https://id.example.org/realms/firefly"],
  "scopes_supported": ["baton.read", "baton.claims", "baton.work", "baton.ledger", "baton.handoffs", "baton.inbox", "offline_access"],
  "bearer_methods_supported": ["header"],
  "resource_name": "firefly baton",
  "resource_documentation": "https://baton.example.org/docs/connectors"
}
```

Keycloak serves the authorization server metadata (`/.well-known/oauth-authorization-server` and OpenID discovery
under the realm).

## Challenges

| Case | Answer |
| --- | --- |
| No token, malformed, expired, wrong issuer, wrong audience, unknown or inactive member | `401` with `WWW-Authenticate: Bearer resource_metadata="https://baton.example.org/.well-known/oauth-protected-resource/mcp", scope="baton.read baton.claims"` |
| Valid token without the scope a tool needs | `403` with `WWW-Authenticate: Bearer error="insufficient_scope", scope="baton.claims", resource_metadata="…"` |
| Surface family switched off for the organization (D31) | a tool error with problem `surface-disabled` naming the surface and the organization (403 at the HTTP level for initialize and discovery calls) |

pyfly's transport emits a bare `Bearer` challenge; baton's middleware in front of it produces the challenges above
(D20) until pyfly adds the parameters.

## Scopes

| OAuth scope | baton scopes | Tools it allows |
| --- | --- | --- |
| `baton.read` | `read` | every read-only tool |
| `baton.claims` | `claims` | `baton_session`, `baton_claim`, `baton_renew`, `baton_release`, `baton_session_end` |
| `baton.work` | `work`, `plans` | `baton_task_*`, `baton_status_post`, `baton_lesson_record` |
| `baton.ledger` | `ledger` | `baton_activity_*`, `baton_result_*` |
| `baton.handoffs` | `handoffs` | `baton_handoff`, `baton_handoff_respond` |
| `baton.inbox` | `inbox` | `baton_ask`, `baton_answer`, `baton_request_handoff` |

Connectors request every scope by default (the person consents once). Effective rights are still the member's
organization and project roles (R17.5).

## Token validation

On every request: a JWT signed by the realm (RS256 or ES256) through pyfly's bounded JWKS validation; `iss` equal to
the configured issuer; `aud` contains the canonical resource URI; `exp` and `nbf` with 30 seconds of leeway; `azp`
is a known client (pre-registered or registered through the dynamic registration policy below); `sub` with `iss`
maps to an active member of the organization (2-second cache, evicted on member deactivation). The first call of a
client creates the member's `connector` device for that client and the agent `mcp:<host>` (R38.6), where `<host>`
comes from the client: `claude-ai` (also used by Claude Desktop), `chatgpt`, `claude-code`, `codex`, `vscode`,
`other`.

baton session, device, runner and delegated tokens (`btn_…`) are also accepted at `/mcp` (header helpers of the
Claude Code and Codex plugins; operator tokens of the Claude API and the OpenAI Responses API).

## Client registration per host (OQ-30)

| Host | Registration | Client id and type | Redirect URIs | Surface family |
| --- | --- | --- | --- | --- |
| claude.ai (web, mobile), Claude Desktop chat and Cowork | Pre-registered: each member enters the client id and secret in their own custom connector's advanced settings, or sends a baton connector token as a fixed bearer header ([ADR 0023](../docs/adr/0023-individual-plans-only.md)) | `baton-claude`, confidential, PKCE S256 required | `https://claude.ai/api/mcp/auth_callback`, `https://claude.com/api/mcp/auth_callback` | `claude_connectors` |
| ChatGPT app (best effort on Plus and Pro, [ADR 0023](../docs/adr/0023-individual-plans-only.md)) | Keycloak dynamic client registration (RFC 7591, anonymous) restricted by client registration policies | assigned at registration, public, PKCE S256 | `https://chatgpt.com/connector_platform_oauth_redirect` (and `https://chat.openai.com/…` while ChatGPT still uses it) | `chatgpt_app` |
| Claude Code, when a person adds the server by hand | Pre-registered public client, `claude mcp add --transport http … --client-id baton-claude-code --callback-port 33418` | `baton-claude-code`, public | `http://localhost:33418/callback` | local |
| Codex, when a person runs `codex mcp login` | Pre-registered public client, `--oauth-client-id baton-codex` | `baton-codex`, public | loopback `http://127.0.0.1/*` | local |
| VS Code (Copilot agent mode) | Pre-registered public client in `.vscode/mcp.json` (`oauth.clientId`) | `baton-vscode`, public | `https://vscode.dev/redirect`, loopback | local |
| Claude Code and Codex through the plugins | No OAuth: header helper prints a baton token | — | — | local |
| Claude API MCP connector, OpenAI Responses API, Agents SDK | Operator-supplied baton service or delegated token | — | — | `api_tokens` |

Dynamic registration policies (Keycloak "anonymous" client registration policies): Trusted Hosts (redirect URIs and
client URIs only on `chatgpt.com` and `chat.openai.com`, host sending verification on), Allowed Client Scopes (the
`baton.*` scopes and `offline_access` only), Full Scope Disabled, Consent Required, Max Clients 200, Allowed Protocol
Mapper Types (the audience mapper only), and no client credentials grant. Registration of any other redirect host is
refused.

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
- PKCE method S256 required on every client that uses the authorization code flow.
- Access token lifespan 10 minutes; refresh tokens rotate; offline access allowed for connectors; SSO session idle
  8 hours.
- The console client `baton-console` (confidential, authorization code, PKCE, redirect `https://<baton>/auth/callback`)
  lives in the same realm.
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
  registration accepted for a `chatgpt.com` redirect and refused for any other; a token for another audience is
  refused; member deactivation makes the next call answer 401 within 5 seconds.
- Release check: the real-surface spike above.
