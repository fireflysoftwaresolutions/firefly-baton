# Sign in as a break-glass admin

This guide shows a break-glass admin how to get into an organization that requires its own provider when that
provider fails, for example when Entra ID is down or its client secret expired, and shows the operator what the
deployment's provider must send for baton to accept the second factor.

A break-glass sign-in goes through the deployment's provider instead of the organization's, needs a second factor
there, and gives a short console session that reaches only what fixes sign-in.

## Before you start

- An admin named you as a break-glass admin under **Sign-in rules** on the **Sign-in** page. An organization that
  requires its provider names 1 or 2.
- You have an account at the deployment's provider, linked to your member: the one you signed in with before the
  organization moved to its own provider.
- That account has a second factor, such as a one-time code app or a security key, and the deployment's provider
  asks for it.

## Sign in

1. Open the address that names both the deployment's provider and your organization by its slug, such as
   `https://baton.example.org/auth/login?provider=deployment&organization=acme` for Acme.

   baton reads the second factor only while it holds the deployment provider's ID token for the organization it
   opens: when the sign-in names that organization, when it is the deployment's only organization, or when it is
   your only membership. A sign-in that names none, such as **Sign in with … instead** on the sign-in page, sends a
   member of several organizations to the organization chooser, which leaves out every organization that requires
   its own provider, because a choice carries no ID token and so no second factor. Naming the organization always
   works, so use this address whatever your memberships.
2. Sign in at the deployment's provider, and complete its second step, such as a one-time code.
3. baton opens a break-glass console session in the organization you named.

If the provider signed you in without a second factor, the page says "Break-glass sign-in needs a second factor":
sign in again and finish the second step. Anyone who is not a break-glass admin reads "Acme signs in through Acme
Entra ID" instead.

## What the session can do

| Aspect | A break-glass session |
| --- | --- |
| Lasts | 1 hour at most |
| Reaches | Every read of the organization; the **Sign-in** page (provider, domains, links, and rules); **People** |
| Does not reach | Any other change, such as work items, claims, or teams |
| Is recorded | The journal records `member.break_glass_signed_in` with which second factor showed, and every admin gets the notice "Omar Haddad signed in with break-glass, through the deployment's provider, for up to 1 hour." |

Typical fixes:

- **The client secret expired:** enter a new one under **Change settings**, then select **Test the changes**; it
  applies when the test passes.
- **The provider is down:** in **Sign-in rules**, choose that the deployment's provider also signs in the
  organization's people, and save with a reason. People sign in the old way until the provider is back; then
  require it again.

## For operators: what counts as a second factor

baton reads the second factor only from the deployment's provider's ID token, never from an organization's
provider, which that organization's admins control. It accepts the sign-in when:

- `amr` holds one of the values of `baton.oidc.second-factor.amr`: `mfa`, `otp`, `hwk`, or `swk` by default (the
  method names of RFC 8176); or
- `acr` equals one of the values of `baton.oidc.second-factor.acr`, which baton then also asks for as `acr_values`
  when a break-glass admin signs in.

Make the deployment's provider send one of them after its second step. With Keycloak, the Authentication Method
Reference mapper puts `otp` in `amr` after the one-time code step; the `operator` realm of the development stack
does exactly that ([Try organization sign-in locally](try-organization-sign-in-locally.md#try-break-glass-with-a-second-factor)).
The [configuration reference](../reference/configuration.md) lists both settings.

## See also

[Require your organization's provider](require-your-organizations-provider.md) ·
[Identity and sign-in](../concepts/identity-and-sign-in.md) ·
[The identity provider is down](../operations/runbooks/identity-provider-down.md)
