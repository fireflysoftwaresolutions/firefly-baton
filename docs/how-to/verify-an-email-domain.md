# Verify an email domain

This guide shows an organization's admin how to prove that the organization owns an email domain, such as
`acme.example`, with a DNS record. Once verified, people who type an email in that domain on the sign-in page go
straight to the organization's provider, and, if you allow it, they join the organization at their first sign-in.

## Before you start

- You are an admin of the organization in baton, and you can add TXT records at the domain's DNS host.
- Adding, changing, and removing a domain ask you to sign in again when your last sign-in is more than 15 minutes
  old, and ask for a reason. Looking a domain up does not.
- A domain routes sign-ins only while the organization's provider is on. You can verify it before.

## Which domains you can claim

baton keeps a domain as a lowercase IDNA name (`bücher.example` becomes `xn--bcher-kva.example`) and compares every
email in that form. A claim must be a name registered under a public suffix, never the suffix itself: baton checks
it against Mozilla's [Public Suffix List](https://publicsuffix.org/), so `co.uk`, `github.io`, or `com` answer "A
public suffix such as co.uk or github.io cannot be claimed; claim a name registered under it." Claim
`acme.co.uk` instead.

A verified domain covers itself only, never its subdomains: `acme.example` routes `ana@acme.example`, never
`ana@eu.acme.example`. Verify `eu.acme.example` on its own. An organization can claim up to 50 domains, and a
domain belongs to one organization of a deployment.

## Add the domain and publish its record

1. In the console, open **Organization**, then **Sign-in**. Under **Verified domains**, type the domain in **Add an
   email domain**.
2. Leave **Anyone whose provider says their email here is verified joins Acme** off unless you want domain joining;
   you can turn it on later. Select **Add the domain**, write why, and confirm.
3. The domain shows **Waiting for the record** and the record to publish:

   | Type | Name | Value |
   | --- | --- | --- |
   | TXT | `_baton-challenge.acme.example` | `baton-domain-verification=` followed by 43 letters and digits |

   The value is drawn anew for your organization and this domain. Add it at your DNS host.

## Verify it

1. Select **Verify**. baton looks the record up now.
2. When it finds it, the domain shows **Verified**. When it does not yet, the page says "baton found no TXT record
   at `_baton-challenge.acme.example` yet": DNS changes can take an hour to show, so try again later. baton looks a
   domain up at most once a minute.
3. If another organization of the deployment verified the domain first, the page says "This domain cannot be
   verified for Acme." and names no organization.

Keep the record. baton looks it up again every day. When the record is gone, the domain shows **Record missing**
and every admin gets a notice such as "baton no longer finds the TXT record of acme.example. Publish it again by Dec
29, or the domain stops routing sign-ins and joining." After 7 days without it, the domain **lapses**: it stops
routing and joining, and every admin is told again. Publish the record again and select **Verify** to restore it.

## Let people join through the domain

With joining on, anyone whose provider says their email in the domain is verified joins the organization as a
member the first time they sign in through the organization's provider. For Google Workspace, their Workspace domain
must also be this domain.

1. Next to the domain, select **Let people join…**, write why, and confirm.
2. To stop, select **Stop joining…**. People already in stay; new people then need an invitation or a mapped group.

An email that an existing member already holds never joins as a second member: that person reads "Ask an Acme
admin for a link." Every admin gets a notice. Send them a link instead; see
[Move members to your provider](move-members-to-your-provider.md).

## Remove a domain

Select **Remove…** next to it, write why, and confirm. Its emails stop going to the provider at once; nobody
already in loses access. Adding it again needs a new record.

## From the API

The page calls `addVerifiedDomain`, `verifyDomain`, `updateVerifiedDomain`, and `removeVerifiedDomain` of the
[REST contract](../../contracts/openapi.yaml), and reads `listVerifiedDomains`. Adding, changing, and removing
accept only a console session signed in within 15 minutes, with its CSRF header. `verifyDomain` accepts an admin's
console session of any age. An admin token and every token an agent holds are refused for all four.

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md#who-signs-a-person-in) ·
[Set up Microsoft Entra ID](set-up-microsoft-entra-id-sign-in.md) ·
[Licenses: the Public Suffix List](../compliance/licenses.md)
