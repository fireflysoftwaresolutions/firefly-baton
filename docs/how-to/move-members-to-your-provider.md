# Move members to your provider

This guide shows an organization's admin how to move people who already sign in to baton through the deployment's
provider over to the organization's own provider, with their work, devices, and agents, and how to unlink an
identity that was linked by mistake. It also shows the member what to do with the link they receive.

baton never matches people by email, so each existing member moves once, with a link: they prove both identities,
the old one and the new one, in the same browser.

## Before you start

- The organization's provider is set up and on; see
  [Set up Microsoft Entra ID](set-up-microsoft-entra-id-sign-in.md) or the guide of your provider.
- Creating links asks you to sign in again when your last sign-in is more than 15 minutes old, and asks for a
  reason. baton sends no email: you send each link yourself.

## Create the links (admins)

1. In the console, open **Organization**, then **Sign-in**, and go to **Moving people to** your provider.
2. Choose one of:
   - **Create links for everyone not moved yet**: one link for each active person who does not sign in through the
     provider yet.
   - A person in the list, then **Create a link**.
3. Write why and confirm. baton says how many links it created and whom it skipped: someone who already signs in
   with the provider, someone with an open link, or someone who is not active.
4. Next to each person, select **Copy link** and send it to them, by email or chat. A link looks like
   `https://baton.example.org/link/lnk_01mafz2mhnez8ar67mbcy2bm3k`.

A link works once, for 7 days. The list shows each link as **Open**, **Used**, **Revoked**, or **Ran out**. To stop
an open link, select **Revoke…**; the person keeps signing in the old way until you send a new one.

A link's address is a record ID, not a password: following it also needs the person's own sign-in the old way, in
the same browser, so a link that reaches the wrong person moves nothing. You can copy it again from the list at
any time.

## Follow your link (members)

1. Open the link your admin sent. The **Move your sign-in** page explains what happens.
2. Select the button that signs you in the way you do today, and sign in.
3. The page names you, as in "You signed in as Ana Ruiz with …" If it is not you, close the page.
4. Select **Sign in with** your organization's provider, and sign in with your own work account.

baton links that account to you, and you are signed in through it. Your work, devices, agents, and claims stay
yours. From now on, sign in with your organization's provider. While your organization requires its provider, the
old sign-in still works for following your link, and reaches nothing but the link.

If the page says "That account belongs to someone else in Acme," the account you used at the provider is linked to
another member already, and nothing changed: sign in with your own account, or ask an admin.

## When someone gets "Ask an Acme admin for a link"

A person who signs in through the provider without a link, with the verified email of an existing member, joins
nobody: baton never makes a second member for one person. They read "Ask an Acme admin for a link." Every admin
gets an inbox notice once a day, such as "An Entra ID identity with Lea Park's email tried to join Acme. If it is
theirs, send them a link …" If it is theirs, create a link for them on **Sign-in**, as in [Create the links](#create-the-links-admins). If the member is
deactivated, reactivate them under **People** first, then send the link.

## Unlink a wrong identity (admins)

If a member's identity at the provider is not theirs, unlink it. The console has no button for it yet; use the REST
operations from your console session:

1. List the member's identities with `GET /v1/members/<mbr_ id>/identities` (`listMemberIdentities`). Each has an
   `idn_` ID and its provider. Issuers and subjects are personal data, shown only here, to admins and to the member.
2. Unlink one with `POST /v1/members/<mbr_ id>/identities/<idn_ id>:unlink` (`unlinkMemberIdentity`) and a body
   such as `{"reason": "Linked the wrong account by mistake"}`. It answers `204`, and the journal records the
   unlink with your reason.

`unlinkMemberIdentity` accepts only a console session signed in within 15 minutes, with its CSRF header; an admin
token and every token an agent holds are refused. The last identity of an active member cannot be unlinked:
baton answers `409 transition-not-allowed`, so nobody is left without a way to sign in. Send the member a new link
after you unlink the wrong one.

## From the API

The **Sign-in** page calls `createIdentityLinks` (with `members` or `all_unlinked`), `listIdentityLinks`, and
`revokeIdentityLink`; the member's link page calls `getMyIdentityLink` and `startMyIdentityLink`. All are in the
[REST contract](../../contracts/openapi.yaml).

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md#a-member-is-a-provider-identity-never-an-email) ·
[Require your organization's provider](require-your-organizations-provider.md) ·
[Verify an email domain](verify-an-email-domain.md)
