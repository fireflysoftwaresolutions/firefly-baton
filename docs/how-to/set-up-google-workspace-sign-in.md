# Set up sign-in with Google Workspace

This guide shows an organization's admin how to sign its people in to baton with their Google Workspace accounts:
create an OAuth client in Google Cloud, add the provider in baton, test it, and turn it on. The examples use Lumen
Research, a research agency whose Workspace domain is `lumen-research.example`.

## Before you start

- You are an admin of the organization in baton. Every change on the **Sign-in** page asks you to sign in again
  when your last sign-in is more than 15 minutes old, and asks for a reason that the journal keeps.
- You can create OAuth clients in a Google Cloud project of your Workspace.
- The baton deployment has the secret store's key ring; without it, baton refuses to keep a client secret. Ask your
  operator ([Rotate keys and tokens](../operations/rotate-keys-and-tokens.md#the-secret-stores-key-ring)).
- You know baton's redirect address: your baton address followed by `/auth/callback`, such as
  `https://baton.example.org/auth/callback`. The **Sign-in** page shows it under **Redirect address to register at
  the provider**.

## Create the OAuth client in Google Cloud

1. In the Google Cloud console, open your Workspace's project and set up its OAuth consent screen for internal
   users, so only your Workspace's accounts can use it.
2. Under **APIs & Services**, then **Credentials**, create an **OAuth client ID** of the type **Web application**.
3. Add baton's redirect address as an **Authorized redirect URI**, and create the client.
4. Copy the **Client ID** and the **Client secret**.

## Add the provider in baton

1. In the console, open **Organization**, then **Sign-in**, and select **Add a provider**.
2. Choose **Google Workspace** and fill in the form:

   | Field | Value |
   | --- | --- |
   | Name on the sign-in button | What people see, such as `Lumen Google` ("Sign in with Lumen Google") |
   | Workspace domain | The domain your Workspace accounts use, such as `lumen-research.example` |
   | Client id | The OAuth client's ID |
   | Client secret | The OAuth client's secret. baton encrypts it and never shows it again |
   | The secret expires on | Leave it empty if the secret has no end date; otherwise every admin is told 30 days before |

3. Select **Add the provider**, write why, and confirm. The provider starts **Off**.

baton asks Google for accounts of the Workspace domain only, and refuses any account whose ID token names no
Workspace domain or another one: a personal Gmail account and another company's Workspace both fail.

Google Workspace sends no groups when someone signs in, so teams are set in baton: the **Teams from groups** section
says so, and there is nothing to map.

## Test it

1. Select **Test sign-in**. A window opens at Google; sign in with your own Workspace account.
2. Back on the **Sign-in** page, **Test sign-in** shows each step and what Google sent: the issuer, the subject,
   the email and whether Google verified it, and the **Workspace domain**. It also says what a sign-in with that
   account would do. A test signs nobody in and links nobody.
3. If a step failed, fix what it names and select **Test again** a minute later. You can test up to 10 times per
   hour.

The provider may keep you signed in, so a test with another account needs a private window or a sign-out at the
provider first.

| The test says | Fix it |
| --- | --- |
| "the account is not in the Workspace domain." | Sign in with an account of the domain, or correct the **Workspace domain** in baton |
| "the ID token is for another application." | The **Client id** in baton |
| The code exchange failed | The client secret, or the redirect URI registered at Google |

## Turn it on

Once a test of the live settings passed in the last 24 hours, the page offers **Turn on Lumen Google**. Select it,
write why, and confirm. Then [verify your email domain](verify-an-email-domain.md),
[move existing members](move-members-to-your-provider.md) with links, and, when everyone has moved,
[require the provider](require-your-organizations-provider.md).

## What differs from other providers

When an admin needs a fresh sign-in before admin work, baton asks other providers for a new password. Google offers
no such request: baton asks Google to show the account chooser and treats the moment the person comes back as the
fresh sign-in. A fresh sign-in through Google Workspace therefore proves a live Google session, and how often Google
asks for the password again follows your Workspace's own session settings.

## From the API

The page calls the REST operations `createIdentityProvider`, `testIdentityProvider`, `getIdentityProviderTest`, and
`enableIdentityProvider` of the [REST contract](../../contracts/openapi.yaml). They accept only a console session
signed in within 15 minutes, with its CSRF header; an admin token and every token an agent holds are refused. No
`baton` command makes these changes.

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md) ·
[Set up Microsoft Entra ID](set-up-microsoft-entra-id-sign-in.md) ·
[Set up another OpenID Connect provider](set-up-another-openid-connect-provider.md) ·
[Find out why a sign-in was refused](find-out-why-a-sign-in-was-refused.md)
