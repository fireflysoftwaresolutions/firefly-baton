# Find out why a sign-in was refused

This guide shows an organization's admin or auditor how to find out why baton refused someone's sign-in, from
what the person saw to the record baton keeps, and what to do about each reason.

## What the person sees

A refused sign-in opens nothing and sends the person back to the sign-in page with a short message. The message
says what the person can do, not what baton checked:

| The sign-in page says | Why |
| --- | --- |
| "… did not sign you in" (access denied) | Most refusals: the provider refused, a check of the ID token failed, or nothing lets the person join |
| "Acme signs in through …" | The organization requires its provider, and the person used the deployment's provider, or their agents stopped because their suspension window ran out |
| "Break-glass sign-in needs a second factor" | A break-glass admin signed in without a second factor |
| "Ask an Acme admin for a link" | The person's verified email belongs to an existing member who signs in another way |
| "That account belongs to someone else in Acme" | The account is linked to another member already |
| "Your membership of Acme is not active" | The member is deactivated |

## What baton records

Each refused sign-in of an organization is a `sign_in.refused` entry in the organization's journal. It holds:

| Field | What it says |
| --- | --- |
| `reason` | One of baton's fixed words, below |
| `purpose` | `sign_in`, `step_up` (a fresh sign-in before admin work), `link` (following a link), or `broker` |
| `provider` | The organization's provider, or nothing for the deployment's provider |
| `member` | The member, only when baton knows who it is from its own records: the member a link or a fresh sign-in is for, or the member a token links to after every check passed. A token that failed a check names nobody |
| `attempt` | The ID of the sign-in attempt, which the server's request log names too |

It never holds an email, the token, the provider's own error text, or any claim the provider sent, so the journal
carries no personal data that an outsider typed. Admins and auditors read the organization's journal, and the
member it names sees it on their live stream.

The journal keeps at most 60 refusals per organization per hour. Past that, baton counts the rest and writes one
`sign_in.refusals_counted` entry for the hour, with the counts by reason and the providers involved, so a flood of
bad sign-ins cannot fill the journal, nor hide that refusals happened. A refused sign-in bound to no
organization, such as one started without an organization in the address, a link, or an email of a verified
domain, is recorded only in the server's log, by its attempt ID.

## Read the refusals

From the REST API, as an admin or auditor:

```http
GET /v1/journal/entries?type=sign_in.
```

The type `sign_in.` is a prefix, so the answer holds both `sign_in.refused` and `sign_in.refusals_counted`, newest
first. Add `from` and `to` to narrow the period.

With the `baton` command, export the organization's chain and search it. `GET /v1/journal/chains` names the chain
whose `kind` is `organization`:

```bash
baton journal export --chain <chn_ id> --output acme-organization.jsonl
grep '"type":"sign_in.refused"' acme-organization.jsonl
```

## What each reason means

| Reason | What happened | What to do |
| --- | --- | --- |
| `not_a_member` | The identity links to no member, and no invitation, verified domain with joining on, or mapped group lets it join | Invite the person, turn on joining for the domain, or map their group |
| `email_of_member` | The identity would join with the verified email of an existing member | If it is that member, send them a link; every admin got a notice |
| `identity_linked_elsewhere` | The identity is linked to another member | Check whose account it is; unlink a wrong identity |
| `member_inactive` | The member is deactivated | Reactivate them in **People** if they should work |
| `provider_required` | The organization requires its provider and the person used the deployment's provider | Tell them to sign in with the organization's provider |
| `second_factor_required` | A break-glass admin's sign-in showed no second factor | Sign in again with the second factor; operators check the second-factor settings |
| `guest` | An Entra ID guest of the tenant (`acct` 1), or a token without `acct` | Guests cannot sign in; add the `acct` optional claim if members are refused |
| `tenant` | The Entra ID token came from another tenant | Someone signed in with an account of another company's tenant |
| `token_version` | The Entra ID token is not version 2.0 | Check the app registration |
| `hosted_domain` | The Google account is outside the Workspace domain | Someone used a personal or another company's Google account |
| `secret_ended` | The client secret's end date passed | Enter a new secret on **Sign-in** |
| `provider_error` | The provider answered the sign-in with an error | Look at the provider's own sign-in logs |
| `token_request` | Exchanging the code at the provider failed | Check the client secret and the redirect address |
| `issuer`, `audience`, `signature` | The ID token names another issuer or application, or its signature does not verify | Check the provider's settings with a test sign-in; repeated ones from strangers may be an attack |
| `expired`, `not_yet_valid` | The token's times are outside 30 seconds of the database's clock | Check the clocks; retry |
| `nonce`, `iss_parameter` | The token or the answer does not belong to this sign-in | Repeated ones may be an attempt to replay a sign-in |
| `auth_time` | A fresh sign-in needed a sign-in in the last 5 minutes, or the token named a future time | Sign in again; for Entra ID, add the `auth_time` optional claim |
| `subject` | The ID token names no subject (`sub`, or `oid` for Entra ID) | Check the provider's settings with a test sign-in |

A test sign-in on the **Sign-in** page is never recorded as a refusal: its result is the test's own, under **Test
sign-in**.

## See also

[Identity and sign-in](../concepts/identity-and-sign-in.md#what-baton-checks-in-every-id-token) ·
[The journal](../concepts/journal.md) · [Events and hooks](../reference/events-and-hooks.md) ·
[Problem types](../reference/problem-types.md)
