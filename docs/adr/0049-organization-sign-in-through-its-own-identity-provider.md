# ADR 0049: Organization sign-in through its own identity provider; Keycloak federates to baton

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) reviewed the threat rows (M1757, answering M1698): his additions are in the table below, and three
  decisions changed with them (D308 to D310). Asked by the developer (sign-in with Entra ID, Google Workspace and other providers, set up by each
  organization, emulated with Keycloak) and the Business analyst (The Oracle) through R61 and OQ-110 to OQ-117 (M1686)
- **Applies:** D283, D289 to D299, D303, D308 to D310, D1108, R16.9, R17.1, R17.7, R38.2 to R38.4, R61.1 to R61.12, UC-44, OQ-110 to OQ-117
- **Revised:** 2026-12-22, decision 6 for D440 (the receiver of a member's open work when a mapping takes them out);
  2026-12-25, decisions 4 and 9 for D1108 (the chooser leaves out every organization that requires its provider, and
  a break-glass admin signs in with the organization named)
- **Amends:** [ADR 0009](0009-identity-tokens-and-authentication.md) (decisions 1 and 8),
  [ADR 0024](0024-agent-held-tokens-and-step-up.md) (decision 1, the provider of a fresh sign-in),
  [ADR 0046](0046-fields-the-console-reads-and-connector-cleanup.md) (decision 13, the chooser)

## Context

Today one provider signs everyone in: `baton.oidc` names one issuer for the whole deployment
(`configuration.py`, `OidcClient`), members are matched by that issuer and the ID token's `sub`, and a first sign-in
needs an invitation or the organization's `member_auto_join_group` (ADR 0009 decision 1). A deployment may hold
several organizations, and a person in several chooses one after the sign-in (D160). Keycloak is that provider in
development and the tests, and in production it is also the authorization server of the MCP connectors
(ADR 0009 decision 8, [mcp-auth.md](../../contracts/mcp-auth.md)): its realm holds the people, the console client,
the connector clients and the dynamic registration policies.

R61 asks for more: each organization signs its people in through its own Microsoft Entra ID tenant, Google
Workspace domain or other OpenID Connect provider, set up by its own admins in the console, with verified domains,
groups mapped to teams, a way to require the provider with break-glass admins, and the same provider behind the
CLI's device login and the chat connectors (R61.11). The developer wants Keycloak to stand in for Entra ID and Google
Workspace locally and in the tests, as other projects do, and baton must not need Keycloak in production unless this
record decides so.

**Forces.**

- **Requirements:** R61.1 (at most one provider per organization, three kinds, code flow with PKCE, full ID token
  checks); R61.2 to R61.4 (set up by an admin with a fresh sign-in, secrets never shown again, a test before turning
  on, later changes applied only after a passing test); R61.5 and R61.6 (DNS-verified domains route and may let
  people join; one organization per domain); R61.7 (groups to teams, from the ID token); R61.8 (require the provider,
  at most 2 break-glass admins with a second factor); R61.9 (a member is an issuer and a subject, never an email);
  R61.10 (no SCIM, so credentials stop after days without a provider sign-in); R61.11 (CLI and chats reach the same
  provider); R61.12 (Keycloak stand-ins prove it).
- **What must not change:** the console stays a backend for frontend with no provider token in the browser
  (ADR 0009); tokens agents hold never carry `admin` (ADR 0024); a token or console session is bound to one
  organization (D160); every state change journals in its transaction, with no secret and no personal data in a
  payload (AGENTS.md); one MCP connector address per deployment (`/mcp`, `/mcp/all`).
- **Quality attributes:** an organization admin who is not the operator must not reach the operator's network
  (multi-tenant safety); a bad change must not lock an organization out; a malicious organization must not take over
  people of another; sign-in adds at most one provider round trip; everything is testable without real tenants.
- **Constraints:** pyfly 26.11.8 (its `ClientRegistration`, `JWKSTokenValidator` and `AuthorizationServer`),
  PostgreSQL 17 with RLS, Keycloak 26.8 for the MCP connectors' dynamic registration (Trusted Hosts, the cleanup),
  the contract tests that compare the public list and the problem types with `openapi.yaml`.

## Decision

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/organization-sign-in-dark.svg">
  <img src="../architecture/diagrams/organization-sign-in-light.svg" alt="The console and the CLI's device approval sign in at baton, which routes each person to their organization's provider or to the deployment provider; chat connectors sign in at Keycloak, which sends every sign-in to baton's broker, so they reach the same provider." width="100%">
</picture>

### 1. Organization providers, beside the deployment's provider (D289, R61.1)

An **organization provider** is a record of baton (`identity_providers`), owned by one organization, of one of
three kinds: `entra_id`, `google_workspace` or `oidc`. An organization has at most one that is not removed in v1
(several later). Until it is turned on, the organization's people sign in through the **deployment provider**, the
server-wide `baton.oidc` of today, which also serves bootstrap and break-glass sign-ins.

### 2. baton speaks OpenID Connect directly to each provider (D289)

baton is a confidential client of each organization provider: authorization code with PKCE S256, `state`, `nonce`,
client authentication by `client_secret_basic` (`client_secret_post` when discovery lists only that), scopes
`openid profile email`. The console, the device approval page (UC-1), step-up and the admin token approval all
happen in a console session, so they all reach the organization's provider without any other change. No broker sits
on this path: Keycloak is not needed for console or CLI sign-in in production.

Every sign-in checks the ID token the same way for every kind (AC-385, D309):

- **Signature:** `alg` one of RS256, PS256 and ES256, never `none` or an HMAC algorithm (`HS*`); the `kid` is looked
  up only in that provider's own key set, never in another provider's or a key embedded in the token (`jwk`, `jku`,
  `x5u` are ignored).
- **Audience:** `aud` holds the client id by exact comparison; when `aud` holds more than one value, `azp` is
  required, and whenever `azp` is present it equals the client id.
- **Times:** `exp`, `iat` and `nbf` (when present) against database time with 30 seconds of leeway (never more than
  60).
- **Binding:** the issuer exactly as the kind defines it, and the `nonce` of the login attempt that `state` names.

What each kind needs and checks beyond those:

| Kind | The admin enters | Issuer and discovery | The subject | Verified email | Groups | Refused |
| --- | --- | --- | --- | --- | --- | --- |
| `entra_id` | Directory (tenant) id, application (client) id, client secret and its end date; groups from `groups` or app `roles` | `https://login.microsoftonline.com/<tenant id>/v2.0`, exactly; discovery at that issuer's well-known path | `oid` (stable across the tenant's applications; `sub` is pairwise per application and kept beside it) | `email` only with `xms_edov` true | `groups` (object ids) or `roles` (app role values); an overage (`_claim_names.groups` or `hasgroups`) changes nothing | `common`, `organizations`, `consumers`, the personal account tenant `9188040d-6c67-4c5b-b112-36a304b66dad`; any token whose `tid` is not the tenant; `ver` other than `2.0`; guests (`acct` = 1) |
| `google_workspace` | OAuth client id, client secret and its end date, the Workspace domain | `https://accounts.google.com`, exactly; `hd=<domain>` on every authorization request | `sub` | `email_verified` true and `hd` equal to the Workspace domain | none: the Sign-in page says "Google Workspace sends no groups at sign-in, so teams are set in baton." | a token without `hd` or with another `hd` |
| `oidc` | Issuer URL (HTTPS), client id, client secret and its end date, the groups claim name (default `groups`, may be none) | the issuer exactly; discovery always at `<issuer>/.well-known/openid-configuration`, never a separate URL | `sub` | `email_verified` true | the named claim, a list of strings | a discovery document that names another issuer or lacks S256 |

The multi-tenant question is settled by the issuer: an Entra application may be registered as multi-tenant at
Microsoft, but baton only ever talks to the one tenant's endpoints and accepts only that tenant's issuer and `tid`.
Every request carries `login_hint` when the person typed an email (at most 254 characters, URL-encoded into the
redirect; logs keep only its domain, never the address), and Entra requests also carry `domain_hint`. The
admin's how-to adds the optional claims `auth_time`, `xms_edov` and `acct` to the Entra registration; the test
(decision 7) fails with the setting to check when one is missing.

> **Amended by [ADR 0051](0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md)** (2026-12-22): a callback that refuses a sign-in is journaled as `sign_in.refused`
> with baton's reason, never the token, the provider's text or an email, at most 60 per organization per hour
> (D326, AC-385).

### 3. A member is an issuer and a subject (D290, R61.9, OQ-110)

A **provider identity** links a member to a sign-in: `member_identities` holds the organization, the member, the
provider (null for the deployment provider), the issuer and the subject of decision 2. Its key is the provider, the
issuer and the subject together, never the subject alone: for Entra ID the tenant's issuer carries `tid`, so the key
is `tid` plus `oid`, since `sub` differs per application. `email`, `upn` and `preferred_username` never identify
anyone. In one organization an identity links to at most one member, and a member may hold several identities (the deployment provider's and the
organization provider's, while they move). Email never links (AC-376): a sign-in whose email matches a member but
whose identity is new is a new person. An email change at the provider updates the member's email at the next
sign-in (EC-133). `members.oidc_issuer` and `oidc_subject` are backfilled into `member_identities` with provider
null and kept until a later contract migration removes them. A new identity with an active member's verified email
does not join as a second member either: it is pointed to a link (decision 5, as amended by
[ADR 0052](0052-what-a-revocation-ends-and-a-members-email-at-a-join.md)).

**Moving to the provider (D296).** An admin creates a **link** for each existing member (7 days, works once,
journaled). The member opens it, signs in the old way (allowed for this purpose even while the provider is required,
in a console session that reaches only the link), then signs in through the provider; baton records that identity
on their member, with their records, devices and work (UC-44 step 6). An identity already linked to another member
of the organization answers 409 `transition-not-allowed`, and nothing changes. An admin may unlink a wrong identity
with a reason; the last identity of an active member cannot be unlinked.

The link's id (`lnk_…`, in `/link/<id>` and `consoleLogin?link=`) is a record id, not a secret (D310): following a
link needs its member's own sign-in the old way in the same browser and then a provider sign-in, so knowing the id
grants nothing, and the admin can copy the link again from the list. Request logs and traces still replace the id
in those paths with `lnk_…`, because it ties a member to a move.

> **Amended** (2026-12-25): revision 0089 is the contract migration that removes `members.oidc_issuer` and
> `oidc_subject`, in `members_history` too, with `members_oidc_uq`, `members_oidc_subject_ix` and
> `baton_sign_in_memberships`. It first links, under a lock on `members`, each member that still has an issuer and a
> subject and no deployment provider identity, as 0047 did, and fails naming the first ten it cannot link before it
> drops anything. `member_identities` alone links a member to a sign-in, and an erasure clears the member's email
> while the identities are unlinked as erased.

### 4. Who signs in where (R61.6, OQ-115)

`GET /auth/login` chooses the provider in this order:

1. `link`: the deployment provider, for the link's member only (decision 3).
2. `organization=<slug>`: that organization's provider when it is on, else the deployment provider. An unknown slug
   behaves as no hint, so a slug cannot be probed.
3. `login_hint=<email>`: the provider of the organization that verified the email's domain, when that provider is
   on; any other email goes to the deployment provider with the hint passed on.
4. Nothing: the deployment provider.

A sign-in through organization X's provider opens a console session in X only. The chooser of D160 stays for
sign-ins through the deployment provider and lists the organizations where that identity is an active member and the
deployment provider still signs them in (X does not require its provider, or the person is one of X's break-glass
admins). The rules hold for one organization per deployment as for several: with one, a domain only picks between
its provider and the deployment's.

> **Amended** (2026-12-25, D1108): the chooser lists no organization that requires its provider, a break-glass
> admin's included. A choice carries no ID token, so it cannot carry the second factor a break-glass sign-in needs
> (decision 9), and listing such an organization led only to a refusal at the choice.
>
> - **Listable.** A membership of `baton_memberships_for_identity` is listable unless its organization requires its
>   provider: `provider_id` is not null (the provider is on) and the sign-in policy is `required`, read under the
>   tenant policy in that organization's read-only unit, only for memberships whose `provider_id` is not null.
> - **The callback, with no organization fixed** (none named, several in the deployment, not a step-up that keeps
>   its session's organization), counts S, the listable memberships, among M, all of them. One listable membership:
>   that organization. Two or more: the chooser over S (a step-up keeps its session's organization when it is in
>   S). None listable and one membership: that organization, with the ID token in hand, so decision 9 decides there
>   (a named break-glass admin with a second factor gets a break-glass session; anyone else `provider-required`).
>   None listable among several: `provider-required`, naming no organization. No membership: invitations and
>   auto-join, as before. A refusal names only an organization the sign-in named, the deployment's only one or the
>   one that invited the person, as `consoleCallback` says.
> - **The choice** of an organization that is not listable, which only a crafted request can make, is still
>   refused by decision 9 with `provider-required`, break-glass admins included.
> - **Break-glass names the organization:** `consoleLogin?provider=deployment&organization=<slug>`. The login attempt
>   binds the organization, so the callback opens it with the ID token in hand and reads the second factor there,
>   the only place `amr` and `acr` are read (D308). The console's sign-in page keeps `?org=` on its button for the
>   deployment's provider, and the operator's break-glass how-to gives the address.
>
> <picture>
>   <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/sign-in-chooser-dark.svg">
>   <img src="../architecture/diagrams/sign-in-chooser-light.svg" alt="A deployment provider sign-in goes to the organization it names, the deployment's only one, or the one a step-up renews, with the ID token in hand. Otherwise baton counts the listable memberships, whose organization does not require its own provider: one, or none listable and a single membership, signs in there with the ID token, where a break-glass admin's second factor is checked; two or more go to the chooser; none listable among several memberships is refused provider-required." width="100%">
> </picture>

### 5. Who joins (R61.6)

A person whose identity links to no member of X joins X only through one of these, as organization role `member`,
journaled with how they joined:

- **an invitation** that names their email, accepted by a sign-in through a provider X accepts (its own when on, the
  deployment provider while X does not require its own) with the kind's verified email (decision 2);
- **a verified domain** whose `join` an admin turned on ("Anyone with a verified email in acme.example joins"), with
  the kind's verified email in that domain (for Google Workspace, `hd` equal to it);
- **a mapped group** (decision 6) present in the ID token.

Anyone else joins nothing and reads "Ask an Acme admin for an invitation."; no other organization is named. The
deployment provider's `member_auto_join_group` keeps working for organizations that use the deployment provider.

> **Amended by [ADR 0052](0052-what-a-revocation-ends-and-a-members-email-at-a-join.md)** (2026-12-22, D342): an
> identity that links to no member and would join by any of the three routes, with a verified email that an active
> member of the organization holds, joins nobody and reads "Ask an Acme admin for a link." (`link-required`);
> `sign_in.refused` records `email_of_member` with that member, and every admin gets one notice per member, provider
> and day. `createInvitation` refuses an active member's email (409 `already-member`).

### 6. Groups map to teams, from the ID token only (D291, R61.7, OQ-111)

A **group mapping** links a group value of the provider (an Entra object id or app role value, a string of the
`oidc` groups claim) to one team as `member` or `lead`, with a display name the admin may type. Mappings target
teams only, never organization roles. At each sign-in through the provider, baton adds the person to the mapped teams
of the groups present and takes them out of mapped teams whose group is gone, with these limits:

- memberships an admin or a lead set by hand (`team_members.source = manual`) and teams without a mapping never
  change;
- taking someone out moves their open work in the team's projects to a lead of the team as one handoff, through the
  same path as `removeTeamMember` with that lead as `work_to` (R59.4, D146, D440): the team's first other active
  lead who is a person, by when they joined the team; a team with no such lead keeps the person, as for the last
  lead below;
- the team's last lead is never taken out: the person stays, and the team's leads and the admins get a notice;
- an Entra overage, or a sign-in with no groups claim at all from a kind that sends one, changes none of the
  person's teams, and the admins get one notice per person per day.

Mapping changes are console-session writes with a fresh sign-in, like the provider's settings (decision 7), and
`identity_provider.mappings_changed` journals the mappings before and after. Each team change a mapping makes at a
sign-in is journaled per member (`team.member_added`, `team.member_removed`, `team.role_changed` with `via`
`mapping`), naming the provider and the console session that sign-in opened.

Reading groups from Microsoft Graph or Google's Directory API is the next release.

### 7. Setting up, testing and turning on (R61.2 to R61.4)

- **Changes:** every write needs the admin's console session signed in within 15 minutes (R16.9), the CSRF header,
  and a reason of 10 to 500 characters journaled in `texts`. Admin tokens and every token an agent holds are refused:
  these operations change who can sign in.
- **Staged changes:** while a provider is off, a change applies at once and voids its last test. While it is on, a
  change to what reaches the provider (tenant, issuer, client id, secret, Workspace domain, groups source) is
  **staged**: sign-in keeps the live settings, the page says the change applies once a test passes, and a passing
  test of the staged settings applies them in its transaction (AC-374). Name and join settings apply at once.
- **Test:** `testIdentityProvider` first reads discovery and the key set server side; a failure there is a result
  naming the step, the cause and the setting to check. Otherwise it answers the authorization URL; the admin signs
  in through the provider (`prompt=login`, `max_age=0`), and `/auth/callback` records the result instead of signing
  anyone in: the checks of decision 2, what arrived (issuer, subject, email and whether it is verified, name, groups
  or the hosted domain) and what a sign-in with that identity would do (the member it would reach, the one it is
  already linked to if any; otherwise how it would join, or that it would be refused or join nobody; and the teams
  it maps to; D320, D341). A test signs nobody in and links nobody, not even an identity whose email matches a
  member. Its callback returns the admin to `/org/sign-in/tested?test=<ipt_ id>`, or `?problem=<slug>` when its
  `state` names no live attempt (D346). Its claims are personal data of the admin and are deleted 24
  hours after the test.
- **Provider text:** an error a provider returns (`error_description`, a discovery document's fields, a token
  endpoint's body) is text an organization admin's provider controls. It reaches the console only as baton's fixed
  words plus the provider's short error code through `sanitize_inline()` (at most 64 characters,
  `IdentityProviderTest.steps[].provider_code`), and never reaches the journal, the logs or an agent.
- **Limits:** at most 10 tests per organization per hour and one discovery or key set fetch per provider per minute
  (429 `rate-limited`), so baton cannot be used to send requests at a host; `verifyDomain` looks a domain up at most
  once a minute.
- **Turn on:** only after a test of the live settings passed within 24 hours (D299); **turn off** sends the organization's
  people back to the deployment provider and is refused while the provider is required. **Remove** is allowed only
  while off; it wipes the secret and keeps the record, its identities and its mappings for the journal and history.

### 8. Client secrets (D292, OQ-112)

- Encrypted with AES-256-GCM under a key ring in the server's environment (`baton.secrets.keys`, key id to 32 random
  bytes, and `baton.secrets.active-key`), never in the database. A 96-bit random nonce per encryption; the associated
  data is `baton-secret-v1`, the organization id, the provider id and the field name, so a ciphertext copied to
  another row does not decrypt. The row keeps the ciphertext, the nonce and the key id; a job re-encrypts under the
  active key after a rotation. The prod profile refuses to start without a key ring.
- Never returned, logged, journaled or kept in an idempotency answer. Answers carry the last 4 characters, the end
  date the admin entered and when it was set (R61.2). From 30 days before the end date, the page and every admin's
  inbox say so; after it, sign-in fails with the problem the console shows (EC-134).
- Certificates and `private_key_jwt` (Entra certificate credentials) are the next release.

### 9. Requiring the provider and break-glass admins (D293, R61.8, OQ-113)

- `putSignInPolicy` sets `required`, the break-glass admins (1 or 2 admins while required, each with an identity at
  the deployment provider and a second factor there, D298) and the suspension window (decision 10). Requiring is refused with 409
  `transition-not-allowed` while the provider is off, while no break-glass admin is named, or when the asking admin's
  console session did not come through the provider.
- While required, the deployment provider signs in none of X's members: the sign-in is refused with
  `provider-required` ("Acme signs in through Microsoft Entra ID.") and the page sends the person on to X's provider.
- A **break-glass sign-in** is a deployment provider sign-in by a named break-glass admin whose ID token shows a
  second factor: `amr` holds one of `baton.oidc.second-factor.amr` (default `mfa`, `otp`, `hwk`, `swk`, RFC 8176),
  or `acr` equals one of `baton.oidc.second-factor.acr`, which baton then sends as `acr_values`. Without it the
  sign-in is refused with `second-factor-required`. A break-glass console session lasts at most 1 hour, reaches only
  the sign-in settings, the members and the organization's reads, is journaled (`member.break_glass_signed_in`) and
  sends every admin a notice. A break-glass admin may stop requiring the provider, with a reason (UC-44 5x).

> **Amended** (2026-12-25, D1108): the second factor is read only where the callback holds the deployment
> provider's ID token for the organization: the sign-in named it, it is the deployment's only one, or it is the
> person's only membership. A break-glass admin therefore names the organization
> (`consoleLogin?provider=deployment&organization=<slug>`); the chooser never lists an organization that requires its
> provider, and a choice of one is refused (decision 4).

### 10. Leaving the company without SCIM (D294, D297, D303, R61.10, OQ-114)

**Who it covers (D303).** While X's provider is on, required or not, the window applies to every member of X who
holds an identity at that provider. Such a member's device, session, runner, delegated and connector tokens answer 401
`provider-required`, and their MCP OAuth access tokens are refused, once their last accepted sign-in is older than
X's window (`sign_in_suspend_after_days`, default 7, 1 to 30, D297). An **accepted sign-in** is one that opens a
console session in X: through X's provider, or through the deployment provider while X does not require its own
(`member_identities.last_sign_in_at` of the identity used, which is baton's database time when it accepted the
sign-in, never a provider's claim, D308; for MCP tokens, their `auth_time`, which the broker sets from that same
record). A service account is outside the provider: its own tokens keep working, and a delegated token stops with
the member it acts for. A person removed at
Entra ID whose only way in is Entra ID stops working after the window whether or not Acme requires it, instead of
keeping a 90-day device token; a person who still signs in through the deployment provider while that is allowed
keeps working, because that sign-in is accepted. Members with no identity at X's provider, and every member while
X's provider is off, keep today's rules: baton cannot tell that they left.

> **Amended by [ADR 0051](0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md)** (2026-12-22): a deployment provider sign-in accepted before X started requiring its
> provider keeps counting (`organizations.sign_in_required_since`), and the window never starts before the
> provider's turn-on, so requiring it moves no deadline, suspends nobody at once and revives nobody (D328).

**What it does.** Two days before a member's tokens would stop, they get an inbox notice ("Sign in through Microsoft
Entra ID by Dec 8 so your agents keep working."). Claims and work stay as they are and end only as R4 says. The next
accepted sign-in lifts the suspension at once. Removing the member in baton still revokes every token within 5
seconds (R17.4). SCIM provisioning stays out of v1: the window bounds how long a person removed at the provider
keeps working, and SCIM would shorten it to minutes in the next release.

### 11. Step-up, device login and admin tokens

A fresh sign-in (ADR 0024) goes to the provider the console session came through (`console_sessions.provider_id`;
the deployment provider for break-glass sessions and organizations without their own). Entra ID and `oidc` get
`prompt=login` and `max_age=0`, and the ID token must carry an `auth_time` within the last 5 minutes. Google has no
`prompt=login`: baton sends `max_age=0` and `prompt=select_account`, and when Google answers without `auth_time`, the
fresh sign-in is the callback's time. A step-up through Google therefore proves a live Google session, not a new
password; the Workspace's own session policy governs how often Google asks (an accepted risk until a real-tenant
check shows `max_age` holds).

**Which claims baton trusts (D308).** An organization's admin runs its provider and can make it assert anything.
Therefore `amr` and `acr` are read only from the deployment provider (the break-glass second factor, decision 9) and never
from an organization provider. An organization provider's `auth_time` counts only inside its own organization: the
freshness of that organization's console sessions (R16.9) and its step-up, which that provider already controls by
signing its people in at all. An `auth_time` more than 60 seconds after database time is refused, and a past one is
stored as given; `console_sessions.auth_time` is never later than the callback's database time. Every time a window
reads outside the ID token (`member_identities.last_sign_in_at`, the broker ID token's `auth_time`) is baton's own
record of the accepted sign-in. Trust follows the provider record the login attempt's `state` binds, never the
issuer string.

The device flow (RFC 8628) and `baton login --admin` keep their contracts: their
approvals happen in console sessions, which now come through the organization's provider.

### 12. One callback for every provider (D295)

`/auth/callback` stays the one redirect address an admin registers at every provider. The login attempt keeps the
provider, the organization, the purpose (`sign_in`, `step_up`, `test`, `link`, `broker`) and, for a test or a link,
the member, all bound to `state`. baton checks the RFC 9207 `iss` response parameter whenever the provider sends it
or advertises `authorization_response_iss_parameter_supported`, and the ID token's issuer always; clients are
confidential with PKCE, so a code sent to the wrong token endpoint is useless without that provider's secret.

### 13. MCP connectors: Keycloak federates to baton (D289, R61.11, OQ-116)

Keycloak stays the authorization server of the chat connectors (dynamic registration, Trusted Hosts, the cleanup,
consent), but holds no people and no organization settings. Its `baton` realm gets one OpenID Connect identity
provider, `baton`, pointing at baton's **broker** (`<public url>/auth/broker`), and the Identity Provider Redirector
as the first step of its browser flow, so every connector sign-in goes to baton, which runs the same routing as the
console (decision 4) and the same provider sign-in, chooser included:

- **Broker endpoints:** discovery, `GET /auth/broker/authorize`, `POST /auth/broker/token` and
  `GET /auth/broker/jwks`, for exactly one confidential client, `baton-broker` (secret in `baton.broker.client-secret`
  and in the realm), whose redirect is Keycloak's broker endpoint, exactly. A live console session is used without a
  second sign-in (Keycloak's consent screen is the confirmation for a client whose redirect is a web page; the
  loopback-only local tools get none, D486); otherwise the person signs in as at the console.
  Any other `client_id` or redirect URI gets an error page (400), never a redirect, so the broker is no open
  authorization server. Codes live 60 seconds and work once, PKCE S256 is required, and the ID token (ES256, 5
  minutes) carries `iss`, `sub` = the member id (`mbr_…`), `aud` `baton-broker`, `nonce`, `auth_time` (baton's
  record of the provider sign-in or of the console session's last fresh sign-in, D308) and `org` = the organization
  id, and no email or name.
- **Signing keys:** a key ring, `baton.broker.signing-keys` (each key with its `kid`) and
  `baton.broker.active-signing-key`. `getBrokerJwks` lists every key of the ring, so a new key is published at least
  10 minutes (the JWKS cache time) before it becomes active, and a retired key stays listed for at least 15 minutes
  after it last signed (the ID token's 5 minutes plus the cache time).
  The token answer's `access_token` is opaque, lives 60 seconds and is accepted nowhere; Keycloak's identity
  provider has user info off.
- **The realm:** no password form, self-registration off, first broker login creates the user by `sub` (no profile
  review, no linking by email), an identity provider mapper imports `sub` into the user attribute `baton_member`
  (sync mode force; the user profile makes it admin-only), and the `baton-mcp` scope maps `baton_member` into the
  access token. `baton-console` and `baton-groups` leave the realm: the console signs in at the deployment provider.
- **baton's MCP resource server** resolves the member from `baton_member` (the member's organization follows), and
  keeps the audience, `azp`, watermark and suspension checks.

Keycloak is needed in production only where OAuth chat connectors are on; the console, the CLI, the plugins' header
helper and connector header tokens need none. Making baton itself the MCP authorization server on pyfly's
`AuthorizationServer` (option D) is the way to remove Keycloak and is left to a later record.

### 14. Verified domains (R61.5)

An admin adds a domain (NFC first, then lowercase IDNA A-label, a registrable name under a public suffix, never a
public suffix itself; every comparison, routing and joining included, uses that form) and baton gives a TXT record: name `_baton-challenge.<domain>`, value `baton-domain-verification=<43
base62>`, about 256 random bits, drawn anew for each organization and domain. A verified domain covers
itself only: `acme.example` routes and admits `ana@acme.example`, never `ana@eu.acme.example`, whose domain is
verified on its own. `verifyDomain` looks it up on demand, and a job every 24 hours. A domain is verified by at most one
organization on a deployment: a claim of a domain another verified answers 409 `domain-taken` ("This domain cannot
be verified for Lumen Research."), naming no organization. When the record is gone, the admins are told the first
day; after 7 days the domain lapses, stops routing and joining, and the admins are told again (EC-132). A lookup that
finds no record answers 422 `domain-unverified`.

### 15. Keycloak stands in for Entra ID and Google Workspace (D283, R61.12)

The emulation is realms of the same Keycloak, each set up to give exactly the claims of the provider it stands in
for, so the kind checks of decision 2 run unchanged:

| Realm | Stands in for | What it emits |
| --- | --- | --- |
| `operator` | The deployment provider | Standard claims; `amr` with `otp` after the OTP step (the Authentication Method Reference mapper), for break-glass |
| `0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f` (a tenant id as the realm name) | An Entra ID tenant | `tid` (hardcoded), `oid` (a user attribute, a GUID different from Keycloak's `sub`), `ver` `2.0`, `groups` as object ids from a multivalued attribute, `roles` from client roles, `xms_edov`, `acct`, `auth_time`; no `email_verified`; one user whose token carries the overage claims instead of `groups` |
| `7d2e9b40-1c55-4f0a-8b6e-2f9d1e3c4a7b` | Another Entra tenant | The same, to prove a token of another tenant is refused |
| `google` | Google Workspace | `hd` per user (absent for a consumer account), `email_verified` per user, no groups |
| `acme-oidc` | Another OpenID Connect provider | Standard claims and a `groups` claim of names |
| `baton` | The MCP authorization server | Federated to baton's broker (decision 13) |

Keycloak's issuer is always `<origin>/realms/<realm>`, so the Entra and Google issuers cannot be copied exactly. Two
settings map the kinds' issuers in the dev and test profiles only: `baton.identity.emulation.entra-authority`
(`http://127.0.0.1:8080/realms`, so the tenant's issuer is `<authority>/<tenant id>`) and
`baton.identity.emulation.google-issuer`. The prod profile refuses to start with either set. Only realm files and
these two settings differ between the emulation and production.

> **Amended by [ADR 0051](0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md)** (2026-12-22): a third setting, `baton.identity.emulation.insecure-issuers`, names the
> hosts whose `oidc` issuer may be http (the `acme-oidc` realm); the API's issuer pattern is `^https?://` and the
> server answers 422 for any other http issuer. The prod profile refuses all three (D307, D327).

## Options considered

| Question | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Where providers live (D289) | A. Organization providers in baton; baton speaks OIDC to each; Keycloak federates to baton for connectors | One place for settings, secrets, routing and joining; transactional with the journal; no Keycloak on the console path; baton hosts a small OpenID provider for one client | **Chosen** |
| | B. Keycloak brokers every sign-in: each provider is a Keycloak identity provider (or a Keycloak organization with domain routing) that baton writes through the admin API | Keycloak handles protocol details and domain routing, but settings and secrets live twice and drift, writes are two-phase across baton and Keycloak, `baton-resource` gains `manage-identity-providers` (and for organizations `manage-organizations`) against D153, the kind checks (`tid`, `oid`, `hd`, `xms_edov`) move into mappers, Keycloak's first broker login links by email unless disabled, and Keycloak becomes mandatory for console sign-in | Rejected |
| | C. One server-wide provider, as today | Nothing to build, but R61 asks each organization to bring its own | Rejected by R61 |
| | D. baton is the MCP authorization server on pyfly; Keycloak leaves production | One identity system and no Keycloak, but it moves dynamic registration, Trusted Hosts, the cleanup and consent out of a tested realm and reopens ADR 0009 decision 8 and the release check of R38.16 | Later record |
| Which claim links (D290) | A. Issuer and the kind's stable subject: Entra `oid` with the tenant issuer, Google and `oidc` `sub` | An Entra app re-registration or a second client id keeps every member linked | **Chosen** |
| | B. Issuer and `sub` for every kind, `oid` and `tid` beside it (the analysis's default) | One rule, but Entra's pairwise `sub` changes with the application, so a new registration orphans every member | Rejected |
| | C. Verified email | Simple, but emails are reassigned and Entra's `email` is not verified (the nOAuth class of takeover) | Rejected (R61.9) |
| Groups (D291) | A. From the ID token only; teams only; an overage or missing claim changes nothing | No outbound Graph or Directory calls, no admin consent for directory reads, no role escalation through a group | **Chosen** |
| | B. Microsoft Graph and Google's Directory API at sign-in | Complete groups and Google groups, but new permissions, a second outbound dependency on every sign-in and admin consent per tenant | Next release |
| | C. Groups to organization roles too | Fewer manual steps, but whoever manages a provider group can make baton admins | Rejected |
| Secrets (D292) | A. AES-256-GCM with a key ring outside the database, bound to its row, staged until a test passes | A database or backup reader gets nothing usable; a typo never locks anyone out | **Chosen** |
| | B. Plaintext behind RLS | No key to manage, but every backup and every `baton_owner` session holds working client secrets | Rejected |
| | C. Keycloak's vault | No new key handling in baton, but it needs Keycloak in production for the console, which option A of D289 avoids | Rejected |
| Break-glass (D293) | A. At most 2 named admins through the deployment provider with a second factor from `amr` or `acr`, a 1-hour session of limited reach | A way in that does not depend on the organization's provider, auditable and narrow | **Chosen** |
| | B. A one-time link from the operator's server host | Works when every provider is down, but needs the operator for every lockout, which R61 wants to avoid | Rejected |
| | C. No break-glass | Nothing to abuse, but an expired secret locks the organization out until the operator edits the database | Rejected |
| Leaving the company (D294) | A. Credentials stop after the window without a provider sign-in while required | Bounded lag without provisioning; people sign in to the console about once a week | **Chosen** |
| | B. SCIM 2.0 in v1 | Minutes of lag, but a provisioning endpoint, per-provider setup and its own tokens, which R61.1 leaves for later | Next release |
| | C. Manual deactivation only | Nothing to build, but a removed person keeps a 90-day device token | Rejected |
| Who the window covers (D303) | A. Every member with an identity at the provider while it is on; any accepted sign-in resets it | Closes the 90-day gap for people whose only way in is the provider, and spares people who may still use the deployment provider | **Chosen** |
| | B. Only while the provider is required, as R61.10 reads | Simplest, but a person removed at Entra ID keeps a device token up to 90 days while the provider is only on | Rejected |
| | C. Every member while the provider is on | Also catches members never linked to it, but suspends people who are still allowed to sign in the other way | Rejected |
| Callback (D295) | A. One callback, `state` binds the provider, `iss` checked | Admins register one address; mix-up is closed by the binding, the `iss` checks and confidential clients | **Chosen** |
| | B. A callback path per provider | The textbook mix-up defense, but one more address per provider to register and more public paths for the same protection | Rejected |
| Moving members (D296) | A. A one-time link per member: old sign-in, then the provider | The person proves both identities; no email matching | **Chosen** |
| | B. Match verified emails at the first provider sign-in | No link to send, but an email decides who someone is, against R61.9 | Rejected |
| Provider claims baton trusts (D308) | A. `amr` and `acr` only from the deployment provider; an organization provider's `auth_time` only inside its organization; windows read baton's own times | Closes the break-glass and cross-organization paths; inside an organization the provider's claim adds nothing its admin could not already do by signing people in | **Chosen** |
| | B. `amr`, `acr` and `auth_time` only from the deployment provider (the review's first wording) | Strictest, but a member whose only way in is the organization's provider could never step up | Rejected |
| | C. Every provider's claims everywhere, as first written | Simplest, but a future `auth_time` keeps a window open and the broker passes a claim on | Rejected |
| ID token algorithms (D309) | A. RS256, PS256 and ES256; `exp`, `iat`, `nbf` against database time with 30 s leeway | Covers the providers' RSA-PSS keys; no symmetric or `none` downgrade | **Chosen** |
| | B. RS256 and ES256 only | One fewer algorithm, but an `oidc` provider signing with PS256 fails its test for no security gain | Rejected |
| | C. Any asymmetric algorithm the key set lists | No list to keep, but the provider would choose what baton verifies | Rejected |
| The link id (D310) | A. A record id; redacted in logs and traces | The admin can copy a link again; possession grants nothing without the member's own two sign-ins | **Chosen** |
| | B. A secret token shown once and stored as its SHA-256 | Defends a link whose use already needs its member, at the cost of revoking and recreating a lost one | Rejected |
| The chooser and organizations that require their provider (D1108) | A. List none of them; the callback counts only listable memberships; a break-glass admin names the organization | The second factor is read in one place, where the ID token is; no schema change; a break-glass admin with several memberships must know the organization's address | **Chosen** |
| | B. List a break-glass admin's required organizations; the pending sign-in keeps the second factor it saw, and the choice opens a break-glass session | No address to know, but a migration of `console_pending_sign_ins`, a second place that carries the break-glass judgment, and the choice's refusal of C-SSO-05 reversed | Rejected |
| | C. List every membership, marking the required ones, whose choice redirects to that organization's provider | Guides ordinary members to their provider, but `SignInOrganization` and the chooser page change, and the chooser becomes a second router beside `consoleLogin` | Rejected |

## Threats

Modeled with the Security engineer's rules for ADR 0009 and 0024 and reviewed by him (M1698, M1757), whose additions
are in these rows; the [threat model](../security/threat-model.md) is his to update with them (EP-26 to EP-29).

| Entry point | Threat (STRIDE) | Mitigation the contract carries |
| --- | --- | --- |
| EP-28 outbound fetches to an organization-entered issuer | Elevation, information disclosure: an organization admin who is not the operator points discovery, JWKS or the token endpoint at the operator's network (SSRF) | HTTPS only; resolve, then refuse loopback, private, link-local, unique local and cloud metadata addresses unless `baton.identity.private-issuers` names the host; connect to the address checked; no redirects; 5 seconds; 64 KiB; discovery only at the issuer's well-known path; token and JWKS endpoints on the issuer's host, or on the hosts the kind allows (Entra `login.microsoftonline.com`; Google `accounts.google.com`, `oauth2.googleapis.com`, `www.googleapis.com`). Every resolved A and AAAA address is checked, and refused besides those ranges: IPv4-mapped IPv6 (`::ffff:0:0/96`), `0.0.0.0/8`, `100.64.0.0/10`, `192.0.0.0/24`, `198.18.0.0/15`, multicast and broadcast; TLS is verified against the host name (SNI) while connecting to the checked address; no proxy from the environment (`trust_env` off); a key set of at most 20 keys; at most one discovery or key set fetch per provider per minute and 10 tests per organization per hour, so baton is no outbound amplifier |
| EP-3 `/auth/callback`, every ID token | Spoofing: a forged or replayed ID token, an algorithm downgrade, or a key from another provider | `alg` RS256, PS256 or ES256, never `none` or `HS*`; `kid` only in that provider's key set, embedded keys ignored; `nonce` of the attempt `state` names; `aud` holds the client id exactly, `azp` required with several audiences and equal to the client id when present; `exp`, `iat`, `nbf` against database time with 30 s leeway, never more than 60 (D309) |
| EP-3 break-glass, step-up, fresh sign-in | Elevation: an organization's provider, which its admin runs, asserts `amr`, `acr` or `auth_time` to pass a judgment | `amr` and `acr` only from the deployment provider; an organization provider's `auth_time` counts only inside its organization, refused when more than 60 s after database time and never stored later than it; every window reads baton's own record of the accepted sign-in, never a provider claim (D308) |
| EP-3 `/auth/callback`, sign-in through another organization's provider | Spoofing: a malicious organization's provider asserts identities to take over people of another organization | A sign-in through X's provider opens only X's session; identities are per organization; the chooser serves deployment provider sign-ins only |
| EP-3, invitations and domain joining | Spoofing by email (nOAuth): an identity with someone else's email becomes that member | The identity key is the provider, the issuer and the subject (Entra `tid` plus `oid`), never `sub` alone; email, `upn` and `preferred_username` never link; invitations and domains need the kind's verified email (Entra `xms_edov`, Google `email_verified` with `hd`, `oidc` `email_verified`) through a provider X accepts; Entra `tid` must be the tenant; multi-tenant and consumer tenants refused |
| EP-3 several providers on one callback | Spoofing (mix-up): a code or token of one provider accepted as another's | `state` binds the provider; RFC 9207 `iss` checked when sent or advertised; the ID token's `iss` exactly; confidential clients with PKCE S256 |
| EP-3 `login_hint` routing, EP-27 domains | Spoofing (phishing): an organization claims another's domain to route its people to a hostile provider | Only DNS-verified domains route; domains compare as lowercase IDNA A-labels after NFC; a verified domain covers itself only, never its subdomains; the TXT value holds about 256 random bits, per organization and domain; one organization per verified domain; the record re-checked every 24 hours and the domain lapsing after 7 days without it; the 409 names no organization |
| EP-3 `login_hint` | Information disclosure: which domains use which provider | `/auth/login` always redirects, never answers JSON; rate limited; an unknown domain goes to the deployment provider; `login_hint` is personal data: at most 254 characters, URL-encoded into the redirect, logged as its domain only |
| EP-27 provider settings | Information disclosure: client secrets read from the database, a backup, a log or an answer | Decision 8 |
| EP-27, EP-28 provider answers | Tampering (injection): an organization-entered provider's `error_description` or discovery fields carry text for the console, the logs or an agent | The console shows baton's fixed words plus the provider's short error code through `sanitize_inline()` (`provider_code`, at most 64 characters); provider text never reaches the journal, the logs or an agent |
| EP-27 provider settings | Denial of service: a wrong secret or tenant locks the organization out | Staged changes applied only by a passing test; turn on only after a pass within 24 hours; requiring refused without a break-glass admin or from a session that did not come through the provider |
| EP-3 break-glass sign-in | Elevation: a stolen deployment provider account bypasses the requirement | At most 2 named admins; a second factor from `amr` or `acr`; 1-hour session reaching only sign-in settings, members and reads; journaled and told to every admin |
| EP-3 group mappings at sign-in | Elevation: whoever manages a provider group gains baton rights | Teams only, never organization roles; mapping writes are console-session writes with a fresh sign-in, journaled with the mappings before and after; each team change a mapping makes is journaled per member with the console session of the sign-in that caused it; the last lead never removed; an overage changes nothing |
| EP-1, EP-10 tokens of a person removed at the provider | Elevation: a 90-day device token outlives employment | Decision 10: device, session, runner, delegated and connector tokens follow their member's window; a service account is outside the provider and keeps working, which is stated; deactivation in baton revokes within 5 seconds |
| EP-26 broker endpoints | Spoofing: a forged ID token or a stolen code makes Keycloak mint a connector token for any member | One confidential client with an exact redirect, and any other client or redirect an error page, never a redirect, so the broker is no open authorization server; PKCE S256; codes single use for 60 seconds; ES256 ID tokens of 5 minutes, signed with a key of the broker's key ring by `kid`, rotated with an overlap in `getBrokerJwks`; the realm imports `baton_member` with sync mode force and users cannot edit it |
| EP-26, EP-12 Keycloak realm | Elevation: Keycloak links a brokered user to another by email, or someone signs in with a Keycloak password | No password form, self-registration off, no email linking in first broker login, no email in the broker's ID token |
| EP-29 identity links | Spoofing: someone else follows a member's link | The link names its member; it needs that member's old sign-in in the same browser and a provider sign-in; 7 days, once; an identity already linked to another member is refused; the link id is a record id, not a bearer secret, so it is not hashed, and request logs and traces redact it in `/link/<id>` and `link=` (D310); `Referrer-Policy: no-referrer` |
| EP-3 step-up through Google | Elevation: a step-up without a new password | Accepted risk (decision 11) until a real Workspace shows `max_age` holds |
| EP-3 `chooseSignInOrganization` (D1108) | Elevation: a choice opens a session in an organization that requires its provider without a second factor | The chooser does not list it; the choice's own check refuses it with `provider-required`, break-glass admins included |
| EP-3 `/auth/callback`, the membership count (D1108) | Elevation and denial of service: a person with one ordinary and one required membership is sent to the chooser and offered the required one | The count reads only listable memberships, so she goes straight to the ordinary one; with none listable and one membership, the callback decides with the ID token in hand |
| EP-3 `/auth/callback`, a refusal after the count (D1108) | Information disclosure: the refusal names an organization found by searching the deployment | With none listable, the refusal names no organization, as `consoleCallback` states |
| EP-3 `consoleLogin?provider=deployment&organization=` (D1108) | Spoofing, elevation: a member who is no break-glass admin names a required organization to pass the requirement | Decision 9 at the callback: `provider-required` for anyone but a named break-glass admin, `second-factor-required` without the deployment provider's `amr` or `acr`; `sign_in.refused` journaled in that organization |
| EP-3 break-glass reachability (D1108) | Denial of service: with the required organization out of the chooser, a break-glass admin cannot get in while the organization's provider is down | The named-organization address and the one-membership path keep the ID token; the sign-in page keeps `?org=` on the deployment provider's button; the operator's how-to gives the address |

## Research

| Claim | Version | Source | Checked | Kind |
| --- | --- | --- | --- | --- |
| Entra's `sub` is pairwise per application; `oid` is the same for every application of the tenant and differs per tenant | Microsoft identity platform, v2.0 ID tokens | <https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference> | 2026-12-22 | primary |
| Past the group limit, Entra sends `_claim_names` and `_claim_sources` (or `hasgroups`) instead of `groups` | same | same | 2026-12-22 | primary |
| `auth_time`, `xms_edov` (email domain owner verified) and `acct` (0 member, 1 guest) are optional claims an app registration adds | same | <https://learn.microsoft.com/en-us/entra/identity-platform/optional-claims-reference> | 2026-12-22 | primary |
| Entra accepts `prompt=login`, `none`, `consent`, `select_account`; its page documents no `max_age` | same | <https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc> | 2026-12-22 | primary |
| Google's `prompt` values are `none`, `consent` and `select_account`; `hd` is the Workspace domain and must be checked to restrict to a domain; `sub` is the stable identifier, not email | Google Identity OpenID Connect | <https://developers.google.com/identity/openid-connect/openid-connect> | 2026-12-22 | primary |
| Google sends `auth_time` only when the request asks for the claim and a setting enables it | same | same | 2026-12-22 | primary |
| Keycloak has the Identity Provider Redirector authenticator, per-mapper sync mode, the Authentication Method Reference (AMR) protocol mapper, ACR to level of authentication mapping, and the realm-management roles `manage-identity-providers` and `manage-organizations` | Keycloak 26 server administration guide | <https://www.keycloak.org/docs/latest/server_admin/index.html> | 2026-12-22 | primary |
| pyfly ships an `AuthorizationServer` with authorization code, PKCE and ID tokens with a nonce, and its endpoints (authorize, token, JWKS, OpenID metadata) | pyfly 26.11.8 | `.venv/…/pyfly/security/oauth2/authorization_server.py`, `endpoints.py` | 2026-12-22 | primary (installed) |

Could not verify:

- Whether Google honors `max_age=0` with a new authentication: its page does not document `max_age`. A real
  Workspace sign-in in the release check settles it (R61.12).
- The exact Keycloak 26.8 names of the identity provider mappers (Attribute Importer, Username Template Importer)
  and the "disable user info" switch: the admin guide page did not name them. The Security engineer's Keycloak suite
  proves the realm file.
- Whether every Entra tenant sends `iss` in the authorization response (RFC 9207): baton checks it only when sent or
  advertised.

## Consequences

- Each organization's admins set up its sign-in without the operator; the operator keeps one deployment provider
  for bootstrap, break-glass and organizations without their own.
- Keycloak leaves the console path and holds no people: it is needed only for OAuth chat connectors. The dev stack's
  Keycloak gains the emulation realms, and the console signs in at its `operator` realm instead of `baton`.
- baton hosts a small OpenID provider for Keycloak (four endpoints, one client, signing keys to rotate).
- A new secret store with a key ring outside the database; the prod profile needs `baton.secrets.keys`.
- The identity context gains providers, domains, mappings, identities, links and a policy; `members.oidc_*` are
  deprecated for one contract migration.
- People sign in to the console through their provider at least once per window while it is required, or their
  agents stop.
- To revisit: several providers per organization, SAML, SCIM, Graph and Directory groups, certificate credentials,
  baton as the MCP authorization server, and Google step-up once a real Workspace is checked.

## Plan of work

The work runs in this order: the schema and the Security engineer's server build in parallel, then the emulation and
the console, then the how-tos. The detailed plan is
`~/Development/.handoff/plans/fireflysoftwaresolutions/firefly-baton/2026-12-22-organization-sign-in.md`.

| Owner | Work | Contract |
| --- | --- | --- |
| Security engineer (The Keymaker) | Review the threat rows and update the threat model; in `identity`: providers and their kinds' checks, the bounded fetcher (SSRF rules), the secret store and key ring, staged changes and tests, routing in `consoleLogin`, the callback's purposes and `iss` check, joining, group sync with the handoff path, identities and links, the policy with break-glass and the second factor, suspension in token validation, domain verification and its job, notices; the broker endpoints on pyfly's `AuthorizationServer`; `realm-baton.json` federated to baton; mcp-auth's `baton_member` resolution | openapi.yaml, events.md, data-model.md, mcp-auth.md, this record |
| Database engineer (Dozer) | The migration of the identity tables of data-model.md, the backfill of `member_identities`, the definer functions for routing and the chooser, RLS on every new tenant table | data-model.md |
| QA engineer (Mouse) | The emulation realms of decision 15, compose and the e2e harness on them, and the e2e scenarios of AC-373 to AC-385 | this record, openapi.yaml |
| Frontend engineer (Trinity) | Regenerate the API types; the Organization › Sign-in page (OQ-109, with the UX designer), the sign-in page's email field and `?org=`, the link page, break-glass and suspension messages | openapi.yaml |
| Technical writer (Ghost) | An admin how-to per kind: Entra ID (app registration, redirect, optional claims, groups or app roles, secret end date), Google Workspace (OAuth client, domain), another OIDC provider; and the operator's key ring and break-glass setup | this record |
