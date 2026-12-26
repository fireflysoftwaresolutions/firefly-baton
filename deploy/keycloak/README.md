# Keycloak realms for firefly baton

This folder holds the baton realm, which the MCP connectors sign in at, and the emulation realms that stand in for
the identity providers organizations sign in through ([see below](#the-emulation-realms)).

`realm-baton.json` is the Keycloak 26.8 realm of the chat connectors: their clients and registration policies
([contracts/mcp-auth.md](../../contracts/mcp-auth.md), [ADR 0009](../../docs/adr/0009-identity-tokens-and-authentication.md),
[ADR 0024](../../docs/adr/0024-agent-held-tokens-and-step-up.md)). It holds no people: its one identity provider is
baton's broker, so every connector sign-in goes to baton and signs the person in as the console does, through the
organization's provider or the deployment provider
([ADR 0049 decision 13](../../docs/adr/0049-organization-sign-in-through-its-own-identity-provider.md)). The console
does not sign in at this realm. Its settings are the threat model's controls C-SE-01, C-SE-04, C-SE-05, C-SE-06,
C-SE-07 and C-SSO-16 to C-SSO-19; a unit test (`packages/server/tests/unit/identity/test_keycloak_realm.py`) loads the
file and checks each one.

## Import

Keycloak replaces `${NAME}` placeholders in an imported realm with environment variables. Set these, then import
(`kc.sh import`, or start Keycloak with `--import-realm` and the file in `/opt/keycloak/data/import/`, as
`deploy/compose/compose.yaml` does; `tools/compose_secrets.py` writes them for development):

| Variable | Value |
| --- | --- |
| `BATON_PUBLIC_URL` | The baton origin, such as `https://baton.example.org` (no trailing slash) |
| `BATON_BACK_CHANNEL_URL` | Optional: the baton origin as Keycloak itself reaches it, for the broker's token and key endpoints, such as an internal address of the replicas; unset, Keycloak uses `BATON_PUBLIC_URL` |
| `BATON_BROKER_CLIENT_SECRET` | A random value of at least 32 characters; the same value goes to baton as `PYFLY_BATON_BROKER_CLIENT_SECRET` |
| `BATON_RESOURCE_CLIENT_SECRET` | A random value of at least 32 bytes; the same value goes to baton as `PYFLY_BATON_KEYCLOAK_CLIENT_SECRET` |

```bash
/opt/keycloak/bin/kc.sh import --file /opt/keycloak/data/import/realm-baton.json
```

Then configure baton for the connectors:

- `baton.mcp.oauth.enabled = true` and `baton.mcp.oauth.issuer = https://<keycloak>/realms/baton`, always named:
  the console's `baton.oidc.issuer` is the deployment provider, never this realm.
- `baton.keycloak.base-url` (Keycloak's internal address), `realm = baton`, `client-id = baton-resource` and its
  value, and `baton.keycloak.max-clients` (default 1000) equal to the realm's Max Clients limit.
- The broker: `baton.broker.redirect-uri = https://<keycloak>/realms/baton/broker/baton/endpoint` (exactly what
  Keycloak sends), the broker client's value above, and a signing key ring (see
  [Rotate the broker's signing key](#rotate-the-brokers-signing-key)). baton refuses to start with connectors on and
  any of these missing.

Keycloak calls the broker's token and key endpoints itself (`<public url>/auth/broker/token` and `/jwks`), at
`BATON_BACK_CHANNEL_URL` when you set it, else at baton's public URL, so it must reach that address; the browser
reaches `/auth/broker/authorize` at the public URL. No secret is committed: the file holds only the placeholders. The
admin REST API does not fill placeholders: import through `kc.sh`, or fill them first (`e2e/harness/keycloak.py`
`realm_with_values`).

`--import-realm` skips a realm that exists. To bring an existing `baton` realm to this file, change it in the
administration console (or `kcadm.sh`): add the `kc-admin-api` scope to `baton-resource`'s default scopes; give its
service account and its scope mappings the `realm-management` roles `view-clients`, `manage-users` and
`manage-clients`; add `offline_access` to the realm's default roles; add the `baton` identity provider, its two
mappers, the two flows and the `baton_member` attribute and mapper as the file has them; then delete the
`baton-console` client, the `baton-groups` scope, the `baton-members` group and every user but
`service-account-baton-resource`, so nobody signs in at the realm without baton.

## What the realm holds

| Setting | Value | Control |
| --- | --- | --- |
| People | none of its own: self-registration, password reset and email login off; no username and password form in any flow | C-SE-07 |
| Identity provider `baton` | baton's broker (`${BATON_PUBLIC_URL}/auth/broker`), OpenID Connect, client `baton-broker` with `client_secret_basic`, PKCE S256, signatures checked with the broker's JWKS, user info off, `login_hint` passed on, sync mode force, `trustEmail` off | C-SSO-16, C-SSO-18 |
| Browser flow `baton browser` | Keycloak's own session, else the identity provider redirector to `baton` | C-SE-07 |
| First broker login `baton first broker login` | creates the user from the broker's `sub` (`idp-create-user-if-unique`, required): no profile review, no linking by email | C-SE-07 |
| `baton_member` | imported from the broker's `sub` (an `mbr_…` member id) with sync mode force; only administrators see or edit it (user profile); the `baton-mcp` scope maps it into access tokens, never ID tokens | C-SE-02 |
| Email | not required (a brokered user has none), and editable only by administrators | C-SE-07 |
| Brute-force detection | on: 5 failures, waits growing by a minute up to 15 minutes | C-SE-07 |
| PKCE | S256 enforced on every client by the `baton-code-flow` client policy; no implicit or password grant | C-SE-07 |
| Tokens | access tokens 10 minutes; refresh tokens rotate and are single use; SSO idle 8 hours, 12 hours at most | C-SE-07 |
| `baton-mcp` scope | the only audience mapper: adds `${BATON_PUBLIC_URL}/mcp` to `aud`; and `baton_member` into the access token | C-SE-02 |
| `baton-claude` | public fallback for Claude connectors, PKCE S256, exact claude.ai and claude.com redirects, consent required | C-SE-01, C-SE-05 |
| `baton-claude-code`, `baton-codex`, `baton-vscode` | public clients with loopback redirects for people who add the server by hand | mcp-auth.md |
| `baton-resource` | baton's own confidential client, client credentials only, for this realm's admin API (the `kc-admin-api` scope gives its token the admin API's audience). Its service account holds three `realm-management` roles of this realm, scope-mapped into its token: `view-clients` (a registered client's redirect URIs tell baton its vendor; session counts), `manage-users` (a revoked connector's consent and sessions end), `manage-clients` (the cleanup marks and deletes unused registered clients). No `manage-realm`, `impersonation` or role of another realm | C-SE-01, C-SE-04, C-SE-06 |
| Default roles | `offline_access` with the account page roles: a connector that asks for `offline_access` gets no token at all without it | mcp-auth.md |
| Client scopes | `basic` (`sub`, `auth_time`) on every client; `baton-mcp` and `basic` are the defaults of registered clients | C-SE-02 |
| Connector clients | the `baton-connectors-act-for-people` policy: a client with the `baton-mcp` scope may not authenticate with a secret, so it never gets a client credentials token (Keycloak applies a policy when any of its conditions holds, so the policy has one) | C-SE-07 |
| Dynamic registration (anonymous) | Trusted Hosts `chatgpt.com`, `chat.openai.com`, `claude.ai`, `claude.com` (redirect hosts and the sending host); consent required; full scope off; at most 1,000 clients; only `basic`, `baton-mcp`, the `baton.*` scopes and `offline_access`; no protocol mapper of their own | C-SE-01, C-SE-05, C-SE-06 |

Keycloak's administration console must not be reachable on the public host: publish only `/realms/` and `/resources/` through the
proxy (Keycloak's `KC_HOSTNAME_ADMIN` on an internal name).

## Rotate the broker's signing key

The broker signs its ID tokens with the active key of `baton.broker.signing-keys` and publishes every key of the ring
at `/auth/broker/jwks`, which Keycloak may cache for 10 minutes; an ID token lives 5 minutes. Rotate in three
deployments, so Keycloak never meets a token whose key it has not fetched:

1. Make a key and add it to the ring, keeping the active key as it is. A key is a P-256 private key in PKCS#8 DER,
   in unpadded base64url:

   ```bash
   openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -outform DER | openssl base64 -A | tr '+/' '-_' | tr -d '='
   ```

   Set `PYFLY_BATON_BROKER_SIGNING_KEYS=k2026=<old key>,k2027=<new key>` and deploy. The new key is published now.
2. At least 10 minutes after every replica serves the new ring, set `PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY=k2027`
   and deploy. The new key signs; the old one stays published.
3. At least 15 minutes after every replica signs with the new key (the ID token's 5 minutes plus the cache's 10),
   remove the old key from the ring and deploy.

A key that may have leaked is removed at once instead (steps 1 and 2 in one deployment, then step 3 right away):
connector sign-ins that are under way fail and start again. Keep the keys in the secret manager, never in a file in
the repository; baton never logs them.

## Not in this file

- The cleanup of registered connector clients unused for 24 hours and the notice to admins at 80 % of the client
  cap (C-SE-06) are baton's hourly job (`identity/application/registered_clients.py`). It counts every client of the
  realm, as Keycloak's Max Clients limit does, and keeps its mark in the client attribute `baton.unused-since`.
- The revocation of a member's consent and sessions for one client when its connector is revoked or the member is
  deactivated (C-SE-04) is baton's call after the revocation commits (`identity/application/connector_revocations.py`).
- The release check on real Claude and ChatGPT accounts: [the runbook](../../docs/security/connector-release-check.md).

## Tests

`packages/server/tests/unit/identity/test_keycloak_realm.py` reads the file; `packages/server/tests/oauth/` starts the
pinned Keycloak with `--import-realm` on it, signs in through baton's broker and checks registration, PKCE,
the audience, the server's `/mcp`, that a revoked connector's offline refresh token stops working, and the cleanup of
an unused registered client (needs Docker).

## The emulation realms

Five realms stand in for the providers of organization sign-in, so the kind checks of
[ADR 0049](../../docs/adr/0049-organization-sign-in-through-its-own-identity-provider.md) (decision 15) run unchanged
in development and in the tests without a real tenant. Each realm has one confidential client for baton (PKCE S256,
redirect `${BATON_PUBLIC_URL}/auth/callback`) and claims only in the ID token and user info.

| File | Realm | Stands in for | Client id | What its ID tokens carry |
| --- | --- | --- | --- | --- |
| `realm-operator.json` | `operator` | The deployment provider | `baton-console` | `sub`, `auth_time`, `name`, `email`, `email_verified`; `amr` `["pwd"]`, or `["pwd", "otp"]` after the OTP step, which the browser flow asks for only when an account's `second_factor` attribute is `on` (break-glass) |
| `realm-entra-0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f.json` | `0f6a3c52-…` | Acme's Entra ID tenant | `5e8f2a1c-7b3d-4c9e-a0f6-1d2b3c4e5f60` | `tid` (the tenant id), `ver` `2.0`, `oid` (the account attribute `oid`, never Keycloak's `sub`), `groups` (object ids from the attribute `entra_groups`), `roles` (the client's roles `Payments.Member`, `Ledger.Lead`), `xms_edov`, `acct` (0 member, 1 guest), `email` without `email_verified`, `auth_time`; Raj Mehta's token carries `_claim_names` and `_claim_sources` instead of `groups` (an overage) |
| `realm-entra-7d2e9b40-1c55-4f0a-8b6e-2f9d1e3c4a7b.json` | `7d2e9b40-…` | Another Entra ID tenant | the same application id (a multi-tenant app) | The same claims; its `omar@acme.example` has Omar's object id and email, so only `tid` and the issuer tell a token of this tenant from Acme's |
| `realm-google.json` | `google` | Google Workspace and consumer Google accounts | `204816537312-baton.apps.googleusercontent.com` | `sub`, `email`, `email_verified` per account, `name`; `hd` per account (absent for the consumer account); no groups and no `auth_time` |
| `realm-acme-oidc.json` | `acme-oidc` | Another OpenID Connect provider | `baton` | Standard claims with `email_verified` and `auth_time`; `groups` with the names of the realm's groups (`payments`, `ledger`) |

The people follow the console's fixture: Omar Haddad, Lea Park, Ana Ruiz, Ben Okafor and Cara Lind of Acme,
and Priya Shah of Lumen Research. Each realm adds the accounts its rules need and one outsider:

| Realm | Accounts beyond the fixture | Outsider |
| --- | --- | --- |
| `operator` | Omar has an OTP credential | `eve` (Eve Moreau) |
| Acme's tenant | `nora.kim@` (in `sg-payments`), `sam@` (no group), `sam2@` (`xms_edov` false), `ana.ruiz@` (Ana's name, its own object id), `raj@` (the overage), a guest `vic@partner.example` (`acct` 1) | `eve@elsewhere.example` |
| The other tenant | `omar@acme.example` (Omar's object id and email) | `kim@tenant-b.example` |
| `google` | `leo@lumen-research.example`, `ivy@lumen-research.example` (`email_verified` false) | `jordan@gmail.example` (consumer), `otto@other-agency.example` (another Workspace) |
| `acme-oidc` | `sam2` (`email_verified` false) | `eve` (Eve Moreau) |

Acme's Entra groups are `sg-payments` (`2b0d4f6e-8a1c-4e3b-9d5f-7c6a8b9e0f12`) and `sg-ledger`
(`4c3e5a7b-9d1f-4a2c-8e6b-0f1a2b3c4d5e`).

### Import them

The development stack imports them at Keycloak's first start: `deploy/compose/compose.yaml` mounts the five files
next to the baton realm, and `uv run python tools/compose_secrets.py` writes their values to
`deploy/compose/.runtime/keycloak.env`. A Keycloak whose `keycloak-data` volume predates them keeps its realms; remove
the volume (`docker compose down -v`) to import them. The realms use the same placeholders as `realm-baton.json`;
`kc.sh import` and `--import-realm` fill them from the environment:

| Variable | Value |
| --- | --- |
| `BATON_PUBLIC_URL` | The baton origin, as for the baton realm |
| `BATON_EMULATION_PASSWORD` | The password of every emulation account (development only) |
| `BATON_EMULATION_OTP_SECRET` | Omar's TOTP secret at the `operator` realm, as raw text (an authenticator app takes its Base32 form) |
| `BATON_OPERATOR_CLIENT_SECRET`, `BATON_ENTRA_ACME_CLIENT_SECRET`, `BATON_ENTRA_OTHER_CLIENT_SECRET`, `BATON_GOOGLE_CLIENT_SECRET`, `BATON_ACME_OIDC_CLIENT_SECRET` | One random secret of at least 32 bytes per realm's client |

Then point baton at them with the dev or test profile's emulation settings:
`baton.identity.emulation.entra-authority = http://127.0.0.1:8080/realms` (a tenant's issuer is
`<authority>/<tenant id>`), `baton.identity.emulation.google-issuer = http://127.0.0.1:8080/realms/google`,
`baton.identity.emulation.insecure-issuers` and `baton.identity.private-issuers` naming Keycloak's host, and
`baton.oidc.issuer = http://127.0.0.1:8080/realms/operator` as the deployment provider. The prod profile refuses to
start with an emulation setting. Never import these realms into a production Keycloak: their accounts share one
password.

### Their tests

`e2e/org_sign_in/test_realms.py` imports every realm into the suite's Keycloak, signs each kind of account in through
the real login and OTP forms and checks every claim of the table; `e2e/org_sign_in/` holds the organization
sign-in scenarios ([docs/testing/strategy.md](../../docs/testing/strategy.md#organization-sign-in)).
