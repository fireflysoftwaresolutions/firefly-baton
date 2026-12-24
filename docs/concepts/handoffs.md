# Handoffs: passing work on without losing it

This page explains handoffs: how baton passes claims, work items, and runs from one person or session to the next,
with their context, so the work goes on where it stopped.

## What a handoff carries

A handoff goes from a sender to a receiver: a teammate, a team, or the sender's own next session. It carries:

- **Claims:** the parts the sender holds, such as a section of a report or a dataset partition.
- **Work items and runs:** the items the sender is responsible for, and the playbook runs on them.
- **Context:** up to five notes, the **current state**, the **next steps**, **decisions**, **open questions**, and
  **gotchas**, so the receiver starts where the sender stopped.

The receiver sees the handoff in their inbox and in the briefing of their next session, and answers it: **accept**,
**decline** with a reason the sender reads, or, while it is open, the sender **withdraws** it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/diagrams/handoff-dark.svg">
  <img src="../images/diagrams/handoff-light.svg" alt="The sender's session hands a claim and its context to a receiver. baton keeps the claim with the sender until the receiver accepts, then moves it to the receiver's session with a new fencing token, so the sender's old token no longer works; a decline returns the claim to the sender." width="100%">
</picture>

## Claims stay safe while the handoff is open

While a handoff is open, its claims still belong to the sender and nobody else can take them; they last until the
handoff's window ends (an unanswered handoff, 1 to 168 hours, a project's claim rule). A claim can be in one open
handoff at a time.

On **accept**, each claim moves to the receiver with a new [fencing token](claims.md#fencing-an-ended-claim-cannot-be-used-by-mistake),
so the sender's old token is refused from then on. On **decline**, **withdraw**, or when the window ends, the claims
go back to the sender's live session with a new token, or are released when the sender has none.

## Where accepted claims go

Accepted claims go to the receiver's live sessions in the handoff's project: which session gets a claim depends on
what the claim covers and where the receiver accepts.

For example, Ana hands Lea the section **4 Recommendation** of EU fee report.docx and an open question about the ECB
survey. In EU fee launch, Lea has a live Claude Cowork session working in EU fee report.docx and a live Claude Code
session in the `acme/fee-engine` repository. Whether Lea accepts in Cowork or in Claude Code, the section and the
question go to her Cowork session: the section belongs to the report, the question goes with it, and Cowork works
there. The console's **Give the claims to** preselects that session. Had Ana also handed over `src/fees/**` of
`acme/fee-engine`, those files would go to the Claude Code session, and the section and the question to the session
Lea accepts in, or to Claude Code when she accepts in the console.

The receiver can name one of their live sessions in the project, which then gets every claim, or park every claim for
a later session. Otherwise baton chooses among the receiver's live sessions in the project, the most recently active
first. In these rules, a program on the Claude Agent SDK or the OpenAI Agents SDK counts as a Claude Code or Codex
session:

- **Everything but files of a git repository,** such as documents, datasets, folder paths, and questions, goes to
  the first of:
  1. The receiver's latest chat or Cowork session working in their source, when the handoff carries no files of a
     git repository and its documents, datasets, and folder paths all belong to one source. Questions belong to no
     source and go with them.
  2. The session that accepts, when it is an agent session (Claude Code, Codex, a chat, or Cowork).
  3. The receiver's latest Claude Code or Codex session.
  4. The receiver's latest chat or Cowork session.
- **Files of a git repository** go to the first of:
  1. The session that accepts, when it is a Claude Code or Codex session.
  2. The receiver's latest Claude Code or Codex session.
- **With no fitting session,** the claims **park**: reserved for the receiver's next session in the project, which
  adopts them when it starts. A Claude Code or Codex session adopts the files of its own repository and every other
  claim; a chat or Cowork session adopts every claim but files of a git repository. Nobody else can claim a parked part. A parked
  claim lapses after the project's maximum hold, and the next one in line gets the part.

Accepting in the console, or with the `baton` command outside an agent, is not accepting in an agent session, so the
claims go to the receiver's latest sessions by the same rules. A console sign-in never receives claims: it is not a
session that can change the work.

## Handoffs to your own next session

At the end of a day, hand your claims to your next session. Your context notes reach the briefing of whichever
session you start next in the project, and the parts stay yours overnight. The [tutorial](../tutorials/first-research-brief.md)
uses this to pass a section from a Claude chat to a ChatGPT chat.

## When someone leaves

When a person is removed from the organization, or loses the right to work in a project, their open work and claims
go to a successor as one accepted handoff, so nothing is left without an owner. When a device or a token is
revoked, the claims its sessions hold are released, while claims already parked and item locks stay with the
person. See [Take over work from someone](../how-to/take-over-work.md).

## See also

[Claims](claims.md) · [Work together: hand work over](../work-together.md#hand-work-over) ·
[ADR 0029: parked claims](../adr/0029-parked-claims-after-an-accepted-handoff.md) ·
[ADR 0052: what a revocation ends](../adr/0052-what-a-revocation-ends-and-a-members-email-at-a-join.md)
