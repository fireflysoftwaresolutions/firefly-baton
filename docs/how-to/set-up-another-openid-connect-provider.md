# Set up sign-in with another OpenID Connect provider

This guide shows an organization's admin how to sign its people in to baton through any provider that speaks
OpenID Connect, such as Okta, Auth0, Ping, or a company Keycloak: register baton at the provider, add it in baton,
test it, and turn it on. For Microsoft Entra ID and Google Workspace, use their own guides, which check more.

## Before you start

- You are an admin of the organization in baton. Every change on the **Sign-in** page asks you to sign in again
  when your last sign-in is more than 15 minutes old, and asks for a reason that the journal keeps.
- The baton deployment has the secret store's key ring; ask your operator if adding a provider answers "This
  deployment has no key ring for client secrets."
- You know baton's redirect address: your baton address followed by `/auth/callback`, such as
  `https://baton.example.org/auth/callback`. The **Sign-in** page shows it.

## What baton needs from the provider

| baton needs | Because |
| --- | --- |
| An HTTPS issuer whose discovery document is at `<issuer>/.well-known/openid-configuration` and names that same issuer | baton reads the provider's endpoints and keys only from there, never from another address |
| PKCE with `S256` listed in the discovery document | Every sign-in uses the authorization code flow with PKCE |
| ID tokens signed with RS256, PS256, or ES256 | baton never accepts `none` or a shared-secret algorithm |
| The authorization, token, and key set endpoints on the issuer's host | baton refuses a document that points them at another host |
| A confidential web client with baton's redirect address, the scopes `openid profile email`, and a client secret | baton authenticates to the token endpoint with the secret |
| `email_verified` in the ID token, true for people whose email the provider vouches for | Only a verified email lets an invitation or a verified domain admit someone |
| `auth_time` in the ID token | A test sign-in and a fresh sign-in before admin work need a sign-in in the last 5 minutes |
| A public address | baton refuses an issuer that resolves to a private, loopback, or cloud metadata address, unless the operator lists its host in `baton.identity.private-issuers` |

To fill teams from the provider, have it put a list of group names in a claim of the ID token, such as `groups`.

## Register baton at the provider

In your provider's admin console, create an OpenID Connect web application (a confidential client) with:

- the sign-in redirect URI set to baton's redirect address;
- the authorization code grant, and the scopes `openid`, `profile`, and `email`;
- optionally, a groups claim in the ID token.

Copy its **issuer** (in Okta, for example, `https://acme.okta.com/oauth2/default`), its **client ID**, and its
**client secret**.

## Add the provider in baton

1. In the console, open **Organization**, then **Sign-in**, and select **Add a provider**.
2. Choose **Another OpenID Connect provider** and fill in the form:

   | Field | Value |
   | --- | --- |
   | Name on the sign-in button | What people see, such as `Acme Okta` |
   | Issuer address | The issuer, exactly as the provider names it in its discovery document |
   | Client id, Client secret | From the provider. baton encrypts the secret and never shows it again |
   | The secret expires on | The secret's end date, if it has one; every admin is told 30 days before |
   | Groups for teams | **A claim that lists groups**, with the **Name of the claim** (`groups` by default), or **No groups** |

3. Select **Add the provider**, write why, and confirm. The provider starts **Off**.

## Test it

1. Select **Test sign-in**. A window opens at the provider; sign in with your own account.
2. **Test sign-in** shows each step, what the provider sent (issuer, subject, email and whether it is verified,
   groups), and what a sign-in with that account would do. A test signs nobody in and links nobody.
3. If a step failed, fix what it names and select **Test again** a minute later. You can test up to 10 times per
   hour.

The provider may keep you signed in, so a test with another account needs a private window or a sign-out at the
provider first.

| The test says | Fix it |
| --- | --- |
| "baton could not read …'s discovery document." | The **Issuer address**; the provider must answer at `<issuer>/.well-known/openid-configuration` |
| "…'s discovery document names another issuer." | Copy the issuer exactly as the document names it, trailing slash included or not |
| "… does not offer PKCE with S256." | Turn on PKCE at the provider |
| "…'s discovery document points … at another host." | Use the provider's own domain for the issuer, or ask its vendor |
| "the ID token is for another application." | The **Client id** |
| "the ID token shows no sign-in in the last 5 minutes." | Have the provider put `auth_time` in the ID token |
| The email shows **not verified** | Have the provider send `email_verified` true for verified addresses |

## Turn it on

Once a test of the live settings passed in the last 24 hours, the page offers **Turn on** with the provider's name.
Select it, write why, and confirm. Then [verify your email domain](verify-an-email-domain.md),
[map groups to teams](map-provider-groups-to-teams.md), [move existing members](move-members-to-your-provider.md),
and, when everyone has moved, [require the provider](require-your-organizations-provider.md).

## From the API

The page calls the REST operations `createIdentityProvider`, `testIdentityProvider`, `getIdentityProviderTest`, and
`enableIdentityProvider` of the [REST contract](../../contracts/openapi.yaml). They accept only a console session
signed in within 15 minutes, with its CSRF header; an admin token and every token an agent holds are refused. No
`baton` command makes these changes.

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md) ·
[Try organization sign-in locally](try-organization-sign-in-locally.md) ·
[Find out why a sign-in was refused](find-out-why-a-sign-in-was-refused.md)
