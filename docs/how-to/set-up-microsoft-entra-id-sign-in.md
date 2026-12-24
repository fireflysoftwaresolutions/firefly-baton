# Set up sign-in with Microsoft Entra ID

This guide shows an organization's admin how to sign its people in to baton through the company's Microsoft Entra
ID tenant: register baton in Entra ID, add the provider in baton, test it, and turn it on. The examples use Acme,
whose tenant ID is `0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f`.

## Before you start

- You are an admin of the organization in baton. Every change on the **Sign-in** page asks you to sign in again
  when your last sign-in is more than 15 minutes old, and asks for a reason that the journal keeps.
- You can create app registrations in the Microsoft Entra admin center.
- The baton deployment has the secret store's key ring. Without it, baton refuses to keep a client secret and
  answers "This deployment has no key ring for client secrets."; ask your operator
  ([Rotate keys and tokens](../operations/rotate-keys-and-tokens.md#the-secret-stores-key-ring)).
- You know baton's redirect address: your baton address followed by `/auth/callback`, such as
  `https://baton.example.org/auth/callback`. The **Sign-in** page shows it under **Redirect address to register at
  the provider**, with a copy button. It is the same for every provider.

## Register baton in Entra ID

1. In the Microsoft Entra admin center, open **App registrations**, then **New registration**.
2. Name it `baton`, choose the single-tenant account type (accounts in this organizational directory only), and add
   a **Web** redirect URI with baton's redirect address. Register it.
3. On the registration's **Overview**, copy the **Application (client) ID** and the **Directory (tenant) ID**.
4. Under **Certificates & secrets**, add a client secret. Copy its value now, because Entra ID shows it once, and
   note the date it expires.
5. Under **Token configuration**, add the optional claims of the **ID** token type that baton needs:

   | Claim | Why baton needs it |
   | --- | --- |
   | `acct` | Tells a member of the tenant (0) from a guest (1). baton refuses guests, and refuses a token that does not say |
   | `auth_time` | When the person signed in. A test sign-in and a fresh sign-in before admin work need one in the last 5 minutes |
   | `xms_edov` | Says that the tenant owns the email's domain. Without it, baton treats the email as unverified, so invitations and verified domains cannot let the person join |
   | `email` | The person's email, for invitations and verified domains |

6. To fill teams from Entra ID, choose one source (you can skip this and set teams in baton):
   - **Security groups:** under **Token configuration**, add a groups claim for security groups, emitted as group
     IDs in the ID token. baton reads each group's object ID.
   - **App roles:** under **App roles**, create a role per team, such as `Payments.Member`, and assign people or
     groups to them in the enterprise application. baton reads the role values.

## Add the provider in baton

1. In the console, open **Organization**, then **Sign-in**, and select **Add a provider**.
2. Choose **Microsoft Entra ID** and fill in the form:

   | Field | Value |
   | --- | --- |
   | Name on the sign-in button | What people see, such as `Acme Entra ID` ("Sign in with Acme Entra ID") |
   | Directory (tenant) id | The Directory (tenant) ID you copied |
   | Application (client) id | The Application (client) ID you copied |
   | Client secret | The secret's value. baton encrypts it and never shows it again |
   | The secret expires on | The date Entra ID gave. Every admin is told 30 days before |
   | Groups for teams | **Security groups** or **App roles**, as you chose in Entra ID |

3. Select **Add the provider**, write why, and confirm. The provider starts **Off**: nobody signs in through it yet.

baton refuses the shared tenants `common`, `organizations`, and `consumers` and the tenant of personal Microsoft
accounts: it signs in only the members of your one tenant, never guests, even if the app registration is
multi-tenant.

## Test it

1. Select **Test sign-in**. A window opens at Microsoft; sign in with your own work account.
2. Back on the **Sign-in** page, **Test sign-in** shows each step: reading the discovery document and the signing
   keys, the sign-in, the code exchange, and the checks of the ID token and of what Entra ID sent. It also shows
   what arrived (issuer, object ID, email and whether it is verified, groups) and what a sign-in with that account
   would do, such as "Signs in as Omar Haddad, the member this account is linked to." A test signs nobody in and
   links nobody.
3. If a step failed, fix what it names and select **Test again**. You can test up to 10 times per hour, and baton
   reads Entra ID's settings at most once a minute, so wait a minute between tests.

The provider may keep you signed in, so a test with another account needs a private window or a sign-out at the
provider first.

| The test says | Fix it in Entra ID or baton |
| --- | --- |
| "the ID token is from another tenant." | The **Directory (tenant) id** in baton |
| "the ID token is for another application." | The **Application (client) id** in baton |
| The code exchange failed | The client secret: add a new one in Entra ID and enter it in baton |
| "the ID token does not say whether this is a guest." | Add the `acct` optional claim |
| "the ID token shows no sign-in in the last 5 minutes." | Add the `auth_time` optional claim |
| "the ID token is not a v2.0 token." | The token version of the app registration, which the test names as `accessTokenAcceptedVersion` |
| The email shows **not verified** | Add the `xms_edov` optional claim |
| **Groups** shows "Too many to send (an overage)" | The person is in more groups than Entra ID puts in a token: use **App roles**, or filter the groups claim to the groups you map |

## Turn it on

Once a test of the live settings passed in the last 24 hours, the page offers **Turn on Acme Entra ID**. Select it,
write why, and confirm. From then on, people who sign in to Acme through its address or a verified domain go to
Entra ID.

Then finish moving your organization:

1. [Verify your email domain](verify-an-email-domain.md), so that people who type their work email go to Entra ID.
2. [Map groups to teams](map-provider-groups-to-teams.md), if you chose groups or app roles.
3. [Move existing members](move-members-to-your-provider.md) with links, so their work, devices, and agents stay
   theirs.
4. When everyone has moved, [require the provider](require-your-organizations-provider.md).

## Change the secret before it expires

Thirty days before the date you entered, every admin gets an inbox notice such as
"Acme's Entra ID secret ends Mar 1, 2027. Sign-in through Entra ID stops then." **Sign-in** shows the same notice
until the day before that date. On the date, the inbox and **Sign-in** say that the secret ends today, and after it
**Sign-in** says that it ended; [Rotate keys and
tokens](../operations/rotate-keys-and-tokens.md#the-identity-providers-client-secrets) quotes each notice. The page
shows the secret's last 4 characters and its end date.

1. Add a new client secret in Entra ID.
2. On **Sign-in**, select **Change settings**, enter it under **New client secret** with its end date, and select
   **Save the changes**.
3. While the provider is on, the change is staged: people keep signing in with the old secret. Select **Test the
   changes**; when the test passes, the new secret applies.
4. Delete the old secret in Entra ID.

After the end date, sign-in through Entra ID fails until an admin enters a new secret.

## From the API

The page calls the REST operations `createIdentityProvider`, `testIdentityProvider`, `getIdentityProviderTest`,
`updateIdentityProvider`, and `enableIdentityProvider` of the [REST contract](../../contracts/openapi.yaml). They
accept only a console session signed in within 15 minutes, with its CSRF header: an admin token from
`baton login --admin` and every token an agent holds are refused, so no script or agent can change who signs in.
No `baton` command makes these changes. An admin's console session or admin token can read the settings with
`GET /v1/organization/sign-in`.

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md) ·
[Try organization sign-in locally](try-organization-sign-in-locally.md) ·
[Find out why a sign-in was refused](find-out-why-a-sign-in-was-refused.md) ·
[Organization: Sign-in](../reference/console/organization.md)
