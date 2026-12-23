# Release check: Claude and ChatGPT connectors on real accounts

Before a release, the developer connects baton to their own Claude account and their own ChatGPT account, signs in,
calls one tool, claims one part of a shared document, and revokes the connector
([mcp-auth.md](../../contracts/mcp-auth.md)). The automated suite cannot do this: only the vendors' own
servers register a client and redirect a real browser. This page is the procedure, about 60 minutes for both
vendors with the vendor path check. The controls it checks are C-SE-01, C-SE-04, C-SE-05, C-SE-06, C-AI-10 and
C-BE-36 in [controls.md](controls.md).

## Contents

- [Before you start](#before-you-start)
- [1. Add the connector and sign in](#1-add-the-connector-and-sign-in)
- [2. Call one tool and claim one part](#2-call-one-tool-and-claim-one-part)
- [3. Revoke the connector](#3-revoke-the-connector)
- [Vendor path check](#vendor-path-check)
- [If a vendor's registration is refused](#if-a-vendors-registration-is-refused)
- [What to record](#what-to-record)

## Before you start

You need:

- A baton deployment reachable from the internet over HTTPS (the vendors' servers call it), with Keycloak's public
  host serving only `/realms/` and `/resources/` ([deploy/keycloak/README.md](../../deploy/keycloak/README.md)). The
  realm must be the current `realm-baton.json`; an older realm needs the changes that page lists.
- baton configured with `baton.mcp.oauth.enabled = true` and the `baton.keycloak.*` settings of `baton-resource`,
  so baton can read a registered client's vendor, revoke sessions, and run the cleanup.
- A member account in baton for yourself, signed in once to the console, and the organization's Claude connectors
  and ChatGPT app surfaces switched on (console, organization settings).
- Your own Claude plan that allows custom connectors, and your own ChatGPT Plus or Pro account with developer mode
  ([ADR 0023](../adr/0023-individual-plans-only.md)).
- Access to Keycloak's administration console on its internal name, for the checks below.

Keep the Keycloak log open while you work (`docker compose logs -f keycloak` in the compose stack): the registration
and sign-in lines in it are the evidence for most checks.

## 1. Add the connector and sign in

Do this once for Claude and once for ChatGPT.

1. In the vendor's connector settings, add a custom connector with the URL `https://<baton>/mcp` and OAuth
   authentication. Leave the client id empty: the vendor registers a client of its own.
2. Watch the Keycloak log. A `CLIENT_REGISTER` event means the vendor registered a client; note its `clientId` (a
   random id). A `CLIENT_REGISTER_ERROR` with `client_registration_policy="Trusted Hosts"` means the registration
   was refused: go to [If a vendor's registration is refused](#if-a-vendors-registration-is-refused).
3. The vendor opens Keycloak's sign-in page. Sign in with your own account.
4. On the consent screen, check that it names who acts for you and asks for the `baton.*` scopes you expect.
   Accept.
5. Back in the vendor, the connector shows as connected.

Expected: in the console, your devices list shows a new connector device (host `claude-ai` or `chatgpt`), and your
inbox holds a notice of the new connector with a revoke link (C-BE-06).

## 2. Call one tool and claim one part

1. In a new chat with the connector on, ask: "Using baton, what is in my inbox?" The vendor calls `baton_inbox`
   and shows your open items.
2. Ask: "Using baton, claim the Budget section of the quarterly report for me." The vendor calls `baton_claim`.
   (Any shared document, dataset or task your team tracks in baton works the same way; the claim names a part of
   it.)
3. Open the console board: the claim is there, attributed to you through the connector (agent `mcp:claude-ai` or
   `mcp:chatgpt`, trust `mcp_connector`).
4. Release the claim from the chat or the console.

## 3. Revoke the connector

1. In the console, revoke the connector device (devices list, Revoke, with a reason).
2. Within 5 seconds, ask the vendor something that needs baton. The call fails; write down exactly what the vendor
   shows. baton answers 401 with "Your baton sign-in ended. Open baton in your chat app's connector settings and
   connect again. Your records in baton are kept." Some vendors show this text, others a generic error.
3. In Keycloak's administration console, open Users, your account, Consents: the vendor's client is gone. Sessions
   shows no offline session for it. Events, Admin events, lists the `DELETE` of `users/<your id>/consents/<client>`
   by `baton-resource`'s service account.
4. In the console's journal for the organization, an `operation.reported` entry with kind
   `connector_sessions_revoked` names the client. Kind `connector_sessions_not_revoked` means Keycloak did not take
   the revocation after three attempts: the connector is still refused by baton (the revocation watermark), but
   check `baton-resource`'s roles and baton's log before you continue.
5. Reconnect from the vendor (a new sign-in). A new connector device appears: a fresh sign-in is the only way back.
   Revoke it again when you are done.

## Vendor path check

A coding host can use the connectors of the Claude account it is signed in to, so its calls can reach baton through
the vendor with the chat connector's OAuth grant. That grant is the only credential whose host-confirmed tools count
as the person (`baton_step_approve`, `baton_assign`, `baton_take_answer`, `baton_distribute_apply`; C-BE-36), and
only from the person's own chat session. The rule this check proves: **a coding host never reaches baton with the
chat connector's grant and a chat client name**, so nothing it calls counts as the person (TM-29).

Two things keep the rule, and the check looks at both:

- **The host name (C-AI-10).** baton records a session's host from the exact `clientInfo.name` of the MCP session.
  Only the names claude.ai, Claude Desktop and ChatGPT send are chat hosts; any other name, `Claude Code` and SDK
  names included, is host `other` or its own coding host, never `mcp:claude-ai`. A session that is not a chat host is
  not the person's own chat, so a confirmed tool answers 409 `session-not-eligible` and changes nothing.
- **The audience (D209).** `/mcp` and `/mcp/all` are one server with one scope check: a token issued for either
  resource is accepted at both, Keycloak's audience mapper names `/mcp`, and `/mcp/all` only lists every tool in
  `tools/list`. Which path a host uses changes what it sees, never what it may do.

Do this once, after [step 2](#2-call-one-tool-and-claim-one-part) for Claude, with the Claude connector still
connected:

1. Open a coding host signed in to the same Claude account (Claude Code with the account's connectors on), and ask it
   to list baton's tools and read your inbox. Note which resource it calls, `/mcp` or `/mcp/all`, from baton's access
   log.
2. Ask it to claim another part of the shared document. On the console board, the claim's agent must not be
   `mcp:claude-ai` or the agent of any other chat host. Write down the host and agent the board shows, and the `clientInfo.name`
   from baton's log line for the session.
3. Ask it to approve a step that waits for you, or to assign a test item to a colleague, with the host's own
   confirmation. Expected: 409 `session-not-eligible`, the step still waits, and the journal holds no
   `step.approved` or `item.assigned` entry for the call.
4. Repeat steps 1 and 3 through the other resource (add the connector again with `https://<baton>/mcp/all` if the
   host used `/mcp`). The answer must be the same.

If the board shows `mcp:claude-ai` for the coding host, or a confirmed tool changes anything, stop the release: the
client name rule or the channel rule is broken. Record the `clientInfo.name` and ask the Security engineer, who
checks whether the vendor changed the name its chat clients send.

## If a vendor's registration is refused

The realm's Trusted Hosts policy checks two things for anonymous registration: every redirect URI must be on
`claude.ai`, `claude.com`, `chatgpt.com` or `chat.openai.com`, and the address that sends the registration must
resolve to one of those hosts. The vendors may register from egress addresses that do not, so the second check may
refuse them (mcp-auth.md, "Dynamic registration policies").

Tell which check refused it from the `CLIENT_REGISTER_ERROR` line and the warning before it: a detail that names a
URI ("URI doesn't match any trusted host or trusted domain") is the redirect check; a detail about the host that
sent the request is the sending-host check.

- **The redirect check refused it.** The vendor uses a redirect baton does not expect. Do not widen the trusted
  hosts; record the URI and ask the Security engineer, who checks it against the vendor's documentation.
- **The sending-host check refused it.** Apply the fallback:
  1. In Keycloak's administration console, open Clients, Client registration, Anonymous access policies, Trusted
     Hosts. Turn "Host sending client registration request must match" off. Leave "Client URIs must match" on and
     the trusted hosts as they are.
  2. Make the same change in `realm-baton.json` (`host-sending-registration-request-must-match` to `false`) in a pull
     request, so the next import keeps it, and record the decision with the vendor and the date.
  3. What still holds: the redirect check (a client can only send codes to the vendor's hosts, also on later
     updates), consent required, PKCE, the cleanup that deletes a registered client unused for 24 hours, and Max
     Clients sized at 5 per member (`max-clients` in the realm equal to `baton.keycloak.max-clients` in baton;
     admins get an inbox notice at 80 percent).
  4. Repeat [step 1](#1-add-the-connector-and-sign-in).
- **Registration still fails, or you cannot change the realm.** Use the pre-registered public client: in the vendor's
  advanced connector settings, enter the client id `baton-claude` (Claude only). For Claude you can also use a
  connector header token from the console as the last fallback (D45).

To see the cleanup work after a refused or abandoned registration, find the client in Clients: after the next hourly
run it carries the attribute `baton.unused-since`; 24 hours later it is gone and the journal holds an
`operation.reported` entry with kind `registered_client_deleted`.

## What to record

Record the outcome in the release's security review, per vendor:

- whether registration needed the fallback, and the Keycloak log line that showed it;
- the consent screen's wording and scopes;
- the tool call and the claim on the board;
- what the vendor showed after the revocation, the consent gone in Keycloak, and the journal entry;
- for the vendor path check: the coding host's `clientInfo.name`, the host and agent the board showed, the resource
  it called, and the answer to the confirmed tool on each resource;
- for the live board's font, one line per host: claude.ai on the web, Claude Desktop, Cowork, the Claude mobile app,
  and ChatGPT on the web (below);
- the time each step took, and anything that did not match this page.

The live board inlines its Manrope font as a `data:` URL, which a host may refuse. In each host, open the board,
open its frame in the browser's developer tools, and run:

```javascript
[...document.fonts].filter((f) => f.family.replace(/"/g, '') === 'Manrope').map((f) => f.status)
```

Record `loaded` (the host allows the inlined font) or `error` (the host builds `font-src 'self'` without `data:`, as
the MCP Apps specification of 2026-01-26 says, and the board shows its fallback, `system-ui`). If every host records
`error`, drop the inlined Manrope from the board: about 25 KB of its 128 KB gzipped file. Under the specification's
own frame policy, checked without a vendor account, the font answers `error` and the board reads well in
`system-ui` at 390 and 720 pixels wide, in light and dark.

Observed on Keycloak 26.8 (e2e `test_connector_broker.py`, 2026-12-23): when baton denies a broker resume (the
person was deactivated between the console sign-in and the resume), baton redirects to Keycloak's broker endpoint
with `error=access_denied`, `state` and `iss`, and Keycloak answers its own 400 page instead of sending the error on
to the connector, so the connector's sign-in waits until the person closes it. No code or token is issued and nothing
loops: accepted as fail closed. Record whether the vendor's page recovers when the person closes it.

See also: [controls.md](controls.md), [threat-model.md](threat-model.md),
[deploy/keycloak/README.md](../../deploy/keycloak/README.md), [mcp-auth.md](../../contracts/mcp-auth.md).
