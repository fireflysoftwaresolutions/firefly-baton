# Require your organization's provider

This guide shows an organization's admin how to make the organization's own provider the only way its people sign
in, how to choose the break-glass admins who keep another way in, and how to set the suspension window that stops
the agents of people who left the company.

## Before you start

- The organization's provider is on, and the people who should keep working have moved to it with their links
  ([Move members to your provider](move-members-to-your-provider.md)).
- You are signed in to the console **through the organization's provider**. baton refuses to require the provider
  from a session that did not come through it, so you cannot lock yourself out with a provider that does not work
  for you.
- You choose 1 or 2 break-glass admins: active admins who also have an identity at the deployment's provider,
  with a second factor there ([Sign in as a break-glass admin](sign-in-as-a-break-glass-admin.md)).
- Saving the rules asks you to sign in again when your last sign-in is more than 15 minutes old, and asks for a
  reason.

## The suspension window

baton does not hear when someone leaves the company at the provider, so it bounds how long they keep working. While
the provider is on, required or not, each member linked to it must sign in to the console at least once per window
(7 days by default, 1 to 30):

| When | What happens |
| --- | --- |
| 2 days before the window ends | The member gets the inbox notice "Sign in through Acme Entra ID by Dec 8 so your agents keep working." |
| The window ends | Their device, session, runner, connector, and delegated tokens answer `provider-required`, so their agents and devices stop. Their claims and work stay as they are, and the journal records `member.sign_in_suspended` |
| They sign in through the provider | The suspension lifts at once |

A sign-in counts when it opens a console session in the organization: through its provider, or through the
deployment's provider while the organization does not require its own. Members without an identity at the provider,
and everyone while the provider is off, keep the usual rules. A service account is outside the provider and keeps
working. Removing a member in baton still ends every token within 5 seconds; the window is for people removed at
the provider only.

## Require the provider and set the window

1. In the console, open **Organization**, then **Sign-in**, and go to **Sign-in rules**.
2. Under **Who signs in with** the deployment's provider, choose **Only** your provider. While something prevents
   it, the page lists what, such as a provider that is off or no break-glass admin.
3. Under **Break-glass admins**, check 1 or 2 admins.
4. Under **Suspension window**, set **Days without a sign-in through** your provider **before a member's agents and
   devices stop**. When you shorten it, the page counts the members the new window would stop at once and those who
   would get the notice at once, and names up to 20, before you save.
5. Select **Save the sign-in rules**, write why, and confirm.

From then on, the deployment's provider refuses the organization's people with `provider-required`: they read
"Acme signs in through Acme Entra ID," and the sign-in page sends them on to it. Only the break-glass admins still
sign in that way, with a second factor.

Requiring the provider moves no member's deadline: a sign-in through the deployment's provider before the
requirement still counts, so nobody is suspended at once by requiring it, and nobody who was already suspended
starts working again. Only a shorter window can stop people at once, which is why the page counts them first.

## Stop requiring it

Choose **The deployment's provider also signs in Acme's people**, select **Save the sign-in rules**, and give a
reason. A break-glass admin can do it too, for example while the provider is down. The provider can be turned off
only while it is not required.

## What members see

- The notice 2 days before, in their inbox.
- When their window ended: the console's sign-in page says "Acme signs in through Acme Entra ID. Sign in with Acme
  Entra ID to go on. If your agents or devices stopped, they work again once you do." The `baton` command and their
  agents get `provider-required`.

## From the API

The page calls `getSignInSettings`, `previewSignInPolicy`
(`GET /v1/organization/sign-in/policy:preview?suspend_after_days=3`), and `putSignInPolicy` of the
[REST contract](../../contracts/openapi.yaml). `putSignInPolicy` accepts only a console session signed in within 15
minutes, with its CSRF header and the settings' version in `If-Match`; an admin token and every token an agent
holds are refused. It answers `409 transition-not-allowed` while the provider is off, while no break-glass admin is
named, or when your session did not come through the provider.

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md#when-people-leave-the-company) ·
[Sign in as a break-glass admin](sign-in-as-a-break-glass-admin.md) ·
[Problem types: `provider-required`](../reference/problem-types.md) ·
[ADR 0051: the window when a provider becomes required](../adr/0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md)
