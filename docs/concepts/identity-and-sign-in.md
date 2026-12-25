# Identity and sign-in

This page explains how people, their devices, and their chat apps prove who they are to baton: which identity
provider signs each person in, how baton knows a person is a member, and why each device and agent holds its own
kind of token.

## People sign in to the console

The console signs people in with OpenID Connect. The browser never holds a provider's token: the server completes
the sign-in and keeps a cookie session, and every change the console sends carries a CSRF header that only the
console's own pages can set.

Two kinds of identity provider can check a person's password:

- **The deployment's provider.** The operator runs one provider for the whole deployment, such as a Keycloak realm.
  It signs in every organization that has no provider of its own, the first admin of a new organization, and the
  break-glass admins of an organization that requires its own provider.
- **The organization's own provider.** An organization can sign its people in through its own Microsoft Entra ID
  tenant, Google Workspace domain, or another OpenID Connect provider such as Okta. Its admins set it up on the
  console's **Organization › Sign-in** page, without the operator. baton talks to that provider directly; no broker
  sits in between.

An organization has at most one provider of its own. Until an admin turns it on, the deployment's provider signs
everyone in.

## Who signs a person in

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/diagrams/sign-in-routing-dark.svg">
  <img src="../images/diagrams/sign-in-routing-light.svg" alt="The sign-in page sends the email a person types, the organization in the address, or a link to /auth/login, which picks one provider: the organization's own provider when its domain is verified or the address names it and the provider is on, otherwise the deployment's provider. Both come back to /auth/callback, which checks the ID token and opens a console session in one organization." width="100%">
</picture>

When someone starts to sign in, baton picks one provider, in this order:

1. **A link** an admin sent: the deployment's provider, for that link's member only. See
   [Move members to your provider](../how-to/move-members-to-your-provider.md).
2. **The organization in the address** (`/sign-in?org=acme`): that organization's provider when it is on,
   otherwise the deployment's provider. An unknown organization behaves as if none were named, so nobody can probe
   which organizations exist.
3. **The work email the person types**: the provider of the organization that verified the email's domain, when
   that provider is on. Any other email goes to the deployment's provider. See
   [Verify an email domain](../how-to/verify-an-email-domain.md).
4. **Nothing**: the deployment's provider.

The sign-in page always answers with a redirect, never with a list, so typing an email reveals nothing about which
domains use which provider. **Sign in with … instead** on the sign-in page asks for the deployment's provider
directly; an organization that requires its own provider accepts that only from its break-glass admins, who name the
organization in the sign-in address ([Sign in as a break-glass admin](../how-to/sign-in-as-a-break-glass-admin.md)).

A sign-in through organization A's provider opens a console session in A only, so a provider that one organization
runs can never sign anyone in to another. A sign-in through the deployment's provider opens the organization the
person belongs to, or lets them choose when they belong to several.

## A member is a provider identity, never an email

baton links a member to a **provider identity**: the provider, its issuer, and the stable subject that provider
gives the person. For Microsoft Entra ID the subject is the account's object ID (`oid`) within the tenant's issuer;
for Google Workspace and other providers it is `sub`. An email address, a user principal name, or a username never
identifies anyone, because providers reuse and reassign them.

That rule has three consequences:

- **An existing member moves with a link.** A member who signs in through the deployment's provider today follows a
  one-time link from an admin, signs in the old way, then through the new provider. baton records the new identity
  on the same member, with their work, devices, and agents.
- **A matching email links nobody.** An identity that is new to the organization is a new person, even when its
  email matches a member. If that identity would join with the verified email of an existing member, baton refuses
  it, tells the person to ask for a link, and tells every admin.
- **A member may hold several identities** while they move: the deployment provider's and the organization
  provider's. An admin can unlink a wrong one, but never an active member's last one.

## Who joins an organization

A person whose identity links to no member joins only through one of these, always as a member, never as an admin:

| Route | What it needs |
| --- | --- |
| An invitation | An admin invited their email, and the provider says that email is verified |
| A verified domain with joining on | An admin turned on **Let people join** for the domain, and the provider says the person's email in it is verified |
| A mapped group | The ID token names a group that maps to one of the organization's teams |

Anyone else joins nothing and reads "Ask an Acme admin for an invitation." Each provider says differently that an
email is verified: Entra ID through the optional claim `xms_edov`, Google Workspace through `email_verified` and the
Workspace domain in `hd`, and other providers through `email_verified`. An email the provider does not vouch for
never lets anyone join.

## What baton checks in every ID token

Each sign-in returns to one address, `/auth/callback`, which you register at every provider. baton then checks the
ID token the same way for every provider:

- The signature uses RS256, PS256, or ES256, with a key from that provider's own key set.
- The issuer is exactly the provider's, the audience holds its client ID, and the token belongs to this sign-in
  (its `nonce`).
- The token is current: `exp`, `iat`, and `nbf` against the database's clock, with 30 seconds of leeway.

Each kind of provider then adds its own checks: Entra ID refuses another tenant, a token that is not version 2.0, a
guest (`acct` 1), and the shared tenants `common`, `organizations`, and `consumers`; Google Workspace refuses an
account outside the Workspace domain. A sign-in that fails a check opens nothing and is recorded in the
organization's journal with a fixed reason; see
[Find out why a sign-in was refused](../how-to/find-out-why-a-sign-in-was-refused.md).

## Changes to sign-in need a person in the console

Every change on the **Sign-in** page changes who can sign in, so baton asks more of it than of other admin work:

- the admin's console session signed in within the last 15 minutes (the console asks you to sign in again first);
- a reason of 10 to 500 characters, which the journal keeps;
- a console session, never a token: an admin token from `baton login --admin` and every token an agent holds are
  refused. No `baton` command makes these changes, on purpose.

The REST operations behind the page, such as `createIdentityProvider` and `putSignInPolicy`, are in the
[REST contract](../../contracts/openapi.yaml); they accept the console's session cookie and CSRF header only.

A change to what reaches the provider (the tenant, the issuer, the client ID or secret, the Workspace domain, or
where groups come from) is **staged** while the provider is on: people keep signing in with the live settings, and
the change applies only when a test sign-in of the new settings passes. A provider turns on only after a test of
its live settings passed in the last 24 hours. A wrong secret or tenant therefore never locks an organization out.

The client secret is encrypted with a key that the operator keeps outside the database
([Rotate keys and tokens](../operations/rotate-keys-and-tokens.md#the-secret-stores-key-ring)). baton never shows
it again, only its last 4 characters and the end date you entered; every admin is told 30 days before that date.

## When people leave the company

baton does not receive a provider's account removals (it has no SCIM provisioning yet), so it bounds how long a
removed person keeps working instead. While an organization's provider is on, each member linked to it must sign in
to the console through an accepted route at least once per **suspension window** (7 days by default, 1 to 30).
Past the window, their device, session, runner, connector, and delegated tokens answer `provider-required`, so
their agents stop; their claims and work stay as they are. Two days before, they get the inbox notice "Sign in through Microsoft
Entra ID by Dec 8 so your agents keep working." Their next sign-in lifts the suspension at once.

Members with no identity at the organization's provider keep the usual rules, and so does everyone while the
provider is off. Removing a member in baton still ends every token within 5 seconds. See
[Require your organization's provider](../how-to/require-your-organizations-provider.md).

## Devices sign in with a code

`baton login` asks baton for a code and prints it; you open the console's **Sign in a device** page, compare the code,
and approve the device (the OAuth device flow, RFC 8628). Because you approve it in a console session, the device's
sign-in goes through the same provider as your console sign-in. The device gets its own token, kept in the
computer's credential store, never in a file.

## Tokens: one kind per job

| Token | Held by | Lasts | Notes |
| --- | --- | --- | --- |
| Console session | The browser, as a cookie | Until sign-out or expiry | Admin actions need a sign-in within the last 15 minutes; a break-glass session lasts 1 hour |
| Device token | A computer's credential store | 90 days, renewed by use | Never carries admin rights; stops with its member's suspension window |
| Session token | One agent session on a device | 12 hours | Given to Claude Code's and Codex's MCP setup by `baton mcp-headers`, which starts a new session when the token expires or is revoked |
| Admin token | `baton login --admin` | 1 hour | Admin rights besides a fresh console session; refused for sign-in changes |
| Connector token | A chat app's connector header | 30 days | Made on **My agents**, shown once; baton tells you 7 days before it ends |
| OAuth grant | Claude or ChatGPT, after you sign in through them | As the realm sets | Registered by the chat app itself |

Every token belongs to one organization. A revoked device or token stops working on every server within 5 seconds,
and its sessions and the claims they hold end with it.

## Agents act on a person's identity

An agent never has an identity of its own that a person did not approve: every agent token is a device's, a
connector's, or a session's token of one person, and the agent's rights are that person's, narrowed by the token's
scopes. See [People and their agents](people-and-agents.md).

## See also

[Set up Microsoft Entra ID](../how-to/set-up-microsoft-entra-id-sign-in.md) ·
[Set up Google Workspace](../how-to/set-up-google-workspace-sign-in.md) ·
[Set up another OpenID Connect provider](../how-to/set-up-another-openid-connect-provider.md) ·
[Try organization sign-in locally](../how-to/try-organization-sign-in-locally.md) ·
[Organization](../reference/console/organization.md) · [Limits](../reference/limits.md#sign-in) ·
[ADR 0049: organization sign-in](../adr/0049-organization-sign-in-through-its-own-identity-provider.md) ·
[Threat model](../security/threat-model.md)
