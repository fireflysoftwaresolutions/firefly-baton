# Problem types

This page lists every error baton answers, by its problem type, with what it means and what to do, for when a
command, an agent, or the console reports one.

Every error of the REST API is an RFC 9457 problem detail (`application/problem+json`). Its `type` is
`https://baton.firefly.dev/problems/<slug>`, and its `slug` member repeats the slug; `detail` says what happened in
words, and extension members carry the facts, such as `conflicts` on a claim conflict. MCP tools answer the same
slug in their text (`Refused (claim-conflict): …`), and the `baton` command prints the detail and exits with the
code of [Exit codes](exit-codes.md).

## Status codes

| Status | What it means |
| --- | --- |
| 400 | The request is malformed |
| 401 | The credentials are missing, invalid, expired, or revoked; the answer has a `WWW-Authenticate` header |
| 403 | You are signed in, but your role, your project role, the token's scope, or a surface does not allow it; at `/mcp`, also an agent that sent a person's own session token |
| 404 | It does not exist, it is in another organization, or you cannot see it |
| 409 | The state does not allow it now: someone holds the part, the item moved on, the handoff was answered |
| 412 | The record changed since you read it; `current` holds the current version |
| 422 | The request is well formed but not valid; `errors` holds each problem with its JSON pointer |
| 428 | The change needs `If-Match` or `base_version` |
| 429 | Too many requests; `Retry-After` says when to try again |
| 503 | baton cannot answer safely now, such as when the database is unreachable; `Retry-After` says when to try again |

## Requests and validation

| Problem type | What it means | What to do |
| --- | --- | --- |
| `bad-request` | The request is malformed: a wrong method, media type, or body size | Fix the request |
| `validation` | A field is missing or invalid; `errors` names each one | Fix the fields `errors` names |
| `reason-required` | The change needs a reason; most operations take 10 to 500 characters | Add a reason that says why |
| `precondition-required` | A change of a versioned record came without `If-Match` or `base_version` | Read the record, then send its version |
| `stale-version` | The record changed since you read it | Read `current`, apply your change again, and retry |
| `idempotency-key-reuse` | The same `Idempotency-Key` came with another body | Use a new key for a new request |
| `rate-limited` | Too many requests in a short time | Wait for `Retry-After`, then retry |
| `credentials-in-address` | A source's address holds a password or a token-like parameter | Remove the credentials from the address |
| `unavailable` | baton cannot answer safely now: the database does not answer, or a lock timed out | Retry after `Retry-After`; changes were not saved |

## Sign-in, tokens, and rights

| Problem type | What it means | What to do |
| --- | --- | --- |
| `unauthorized` | No credentials, or credentials baton does not accept | Sign in again: `baton login`, or the console |
| `token-expired` | The token is past its end | Sign in again |
| `token-revoked` | Someone revoked the token | Sign in again; ask your admin if you did not expect it |
| `device-revoked` | This device was revoked | Run `baton login` to approve the device again |
| `membership-inactive` | Your membership of the organization is not active | Ask an admin |
| `provider-required` | Your organization signs in through its own provider, and you have not signed in there within its window | Sign in to the console through your organization's provider |
| `second-factor-required` | A break-glass sign-in came without a second factor | Sign in again with your second factor |
| `link-required` | Your organization's provider knows you, but your account is not linked to a member | Ask an admin for a link that moves your sign-in |
| `invitation-required` | The sign-in worked at the identity provider, but no invitation, verified domain or mapped group lets you join the organization | Ask an admin of the organization for an invitation |
| `already-member` | The email you invite belongs to a member already | Use the member's account, or a link |
| `invitation-open` | The email you invite has an open invitation; `invitation` names it | Withdraw it with `baton invite revoke`, or wait until it expires |
| `forbidden` | Your role does not allow it, or you are a viewer of the project. In an import by a member without admin: the identity map maps a machine or an identity to another member, while a member's own import maps every one to themself. At `/mcp`: an agent sent the token of a person's own session, the one behind their `baton` commands in a terminal, as an older `baton` command does | Ask a maintainer of the project, or an admin. In an import, map only your own machines: `baton import` sends only the audit trails of the machines the map names, so leave another person's machine out, or ask an admin to import it. At `/mcp`, update the `baton` command and restart the agent, so it starts its own session |
| `insufficient-scope` | The token lacks the scope the operation needs | Use a token with that scope |
| `recent-sign-in-required` | An admin action from a console session signed in more than 15 minutes ago | Sign in again, then repeat it |
| `person-required` | An agent tried to change another person's work, or something only a person decides | The person makes the change in the console or in their own terminal; `how` names where |
| `person-confirmation-required` | The `baton` command asked for a change a person must confirm | Approve it on the console page the answer names, then the command sends it again |
| `surface-disabled` | The organization switched this surface off, such as Claude connectors. To an active member's own or delegated credential, `organization` names the organization and `contact` says whom to ask, as the organization's setting chose: nobody (the default; the console lists the admins), up to 3 admins by display name, or the admins' own text. A service token gets neither | Ask an admin to switch it on. An admin chooses what the refusal names with `surface_contact` in `PATCH /v1/organization` |
| `authorization-pending` | A device sign-in waits for its approval | Approve the code in the console; the command keeps asking |
| `slow-down` | A device sign-in asks too often | Nothing: the command waits longer between asks |
| `expired-token` | A device sign-in's code expired | Run `baton login` again |
| `access-denied` | A device sign-in was denied | Run `baton login` again if you meant to approve it |
| `not-found` | It does not exist, or you cannot see it | Check the id and the project |

## Claims

| Problem type | What it means | What to do |
| --- | --- | --- |
| `claim-conflict` | Someone holds an overlapping part; `conflicts` names who, since when, why, and until when | Wait in line, ask for a handoff, or pick other work |
| `queue-full` | 50 requests already wait for this part | Try again later, or ask the holder directly |
| `claim-no-longer-held` | The claim ended, or moved to someone else, before your action; your fencing token is old | Read who holds it now; claim again if it is free |
| `confirmation-required` | Breaking a claim of an active session needs a confirmation | Confirm the break, or wait |
| `root-claim-needs-maintainer` | Claiming a whole folder, repository, or other source needs a maintainer of the project or an organization admin, because the project enforces claims. The detail names the source's kind and the project | Claim the part you work on, or ask a maintainer |
| `invalid-path` | A path is absolute, has `..`, or is otherwise not a repository path | Use a relative path inside the repository |
| `invalid-pattern` | A pattern uses `?`, `[ ]`, `{ }`, `!`, or `\`, or is too long | Use literal names, `*` within a name, and `**` across folders |
| `too-many-patterns` | More than 100 patterns in one claim | Split the claim |
| `too-many-paths` | More than 10,000 paths in one check | Check in batches |
| `binding-overlap` | A source's path prefix overlaps another project's binding of the same source | Bind a prefix no other project uses |
| `alias-conflict` | A document's address and its provider id were paired differently before | Check which document you mean |
| `fail-closed` | baton is unreachable and the project fails closed, so the hook denies the edit | Wait for baton, or ask the contact the message names |

## Work items, plans, and runs

| Problem type | What it means | What to do |
| --- | --- | --- |
| `transition-not-allowed` | The item or step is in a state that does not allow this; `allowed_transitions` lists what does | Do one of the allowed transitions |
| `criteria-unchecked` | The item's done-when criteria are not all checked | Check the criteria, then finish it |
| `children-open` | The item still has open child items; `children` lists them | Finish or move the children first |
| `dependency-cycle` | The dependency would make a cycle | Remove one of the dependencies |
| `item-locked` | Someone else holds the item's lock | Comment, or ask them to hand it over |
| `work-in-progress` | Someone works on that unit now; the answer names them and the handoff that would move it | Ask them for a handoff |
| `run-in-another-project` | A session started, closed, resumed, or carried a step or a run of another project's run; `run_project` names that project, such as EU fee launch (`acme/eu-fee-launch`), and nothing changed. Approving a step and recording an activity on another project's item stay open | Start a session in the run's project and do it there |
| `work-in-flight` | The change would leave open work without an owner, such as archiving a team that owns an active project | Move or finish that work first |
| `last-lead` | The change would leave a team without a lead | Name another lead first |
| `self-approval` | You cannot approve work done on your own behalf | Ask another maintainer |
| `capability-missing` | The agent lacks the capability the unit needs | Give it to a person, or to an agent that has it |
| `entry-criteria-unmet` | A playbook step cannot start yet; the answer names the first criterion that fails | Meet that criterion |
| `exit-criteria-unmet` | A step cannot close; the answer lists the results, checks, and approvals still missing | Record them |
| `citation-required` | A finding came without a citation | Add at least one citation |
| `archived-project` | The project is archived and takes no new claims or changes | Unarchive it, or work elsewhere |
| `selection-changed` | The lessons a bulk confirmation selects changed since you counted them; `current_count` says how many now | Review the selection and confirm again |

## Handoffs and sessions

| Problem type | What it means | What to do |
| --- | --- | --- |
| `already-accepted` | Someone accepted the handoff already | Nothing: read who did |
| `carried-elsewhere` | The claim is already in another open handoff | Withdraw that handoff first |
| `session-not-eligible` | The session named to receive claims, or to answer an approval, cannot: it ended, works elsewhere, or is not the person's own chat | Choose another session, or answer from your own chat or the console |
| `session-required` | A tool needs a baton session and none was given | Call `baton_session` first and pass its `session` |
| `session-ended` | The session ended | Start a new session |

## The registry

| Problem type | What it means | What to do |
| --- | --- | --- |
| `schema-version-unknown` | The write names a version of a type, kind, or playbook the registry does not have | Name a published version |
| `schema-withdrawn` | That version was withdrawn; `fixed_by` names its replacement | Use the version `fixed_by` names |
| `schema-too-expensive` | The document takes too long to validate | Simplify the document or its schema |
| `item-type-taken` | The type's key or prefix is taken, or reserved | Choose another key or prefix |

## Past moments and the journal

| Problem type | What it means | What to do |
| --- | --- | --- |
| `as-of-in-future` | The moment is after now | Pick a moment before now |
| `as-of-before-retention` | The moment is older than the journal keeps; `oldest_as_of` is the oldest that works | Pick a later moment |
| `as-of-on-write` | A change came with `as_of`, and nothing changed | Go back to now to make changes |
| `verification-running` | Another verification of the organization runs now | Wait for it to end |
| `legal-hold` | The organization is under a legal hold, so this cannot be removed now | Wait for the hold to end |

## Imports

| Problem type | What it means | What to do |
| --- | --- | --- |
| `import-open` | Another import of the repository is open; `open_import` says who started it | Resume it with the same command, or end it with `baton import abandon` |
| `import-chain-broken` | An audit record does not verify, is not bound to its chain (another chain than its file's, or a machine the identity map does not name), lies past a reported break, or arrived behind its chain's head that the organization did not apply; `chain` and `position`, or `file` and `first_bad_line`, say where | See [Import from devkit](../import-from-devkit.md#audit-records-baton-could-not-verify) |

A member's own import whose identity map maps a machine to another member answers `forbidden`, and an admin's
import that does so without a recent sign-in answers `recent-sign-in-required` (see
[Sign-in, tokens, and rights](#sign-in-tokens-and-rights)).

## Organization sign-in

| Problem type | What it means | What to do |
| --- | --- | --- |
| `domain-taken` | Another organization verified that email domain | Use a domain your organization owns |
| `domain-unverified` | baton found no TXT record that proves the domain | Add the record the console shows, then verify again |

## See also

[Exit codes](exit-codes.md) · [REST API](rest-api.md) · [Limits](limits.md) ·
[REST contract](../../contracts/openapi.yaml)
