# Claims: who changes which part, right now

This page explains claims, baton's way of keeping people and agents from overwriting each other: what a claim
covers, how long it lasts, what happens when two people want the same part, and why a claim that ended cannot be
used by mistake.

## A claim says "I change this part now"

Before you or your agent change a part of the shared work, you claim it. Anyone else who asks for an overlapping
part learns who holds it, since when, why, and until when, and gets three options: wait in line, ask the holder for
a handoff, or pick other work.

A claim can cover any part of the work:

| Kind | Examples |
| --- | --- |
| A part of a document | A section by its heading, a slide, a sheet range, a page, a quoted passage |
| A whole document | `Heat pump brief.docx` |
| A dataset | `sales.orders`, or one of its partitions |
| A named resource | A research question, a topic, a deliverable |
| A work item or an activity | `RS-…`, or one session's work inside an item |
| Paths of a folder or a repository | `drafts/de-interviews.md`, `reports/2026/**` |

Claims on documents, parts, datasets, and folder paths are **advisory**: baton grants them, orders them, and tells
everyone who asks, but it cannot lock a file in SharePoint or Google Drive. Claims on repository paths are also
checked by Claude Code's and Codex's hooks before each edit, and by git hooks at commit and push.

## Modes

| Requested, while another holds | Exclusive | Shared | Intent |
| --- | --- | --- | --- |
| **Exclusive** (I change it) | conflict | conflict | allowed, both are told |
| **Shared** (both change it, with care) | conflict | allowed | allowed, both are told |
| **Intent** (I am about to) | allowed, both are told | allowed, both are told | allowed, both are told |

Your own session's claims never conflict with each other. Another session of yours does conflict, and the answer
calls it your other session, so your Claude and your ChatGPT do not overwrite each other either.

A project's claim rules decide whether a conflict is refused (`enforce`) or only warned (`advise`); see
[Project settings](../reference/console/project-settings.md#claim-rules).

## How long a claim lasts

A claim lasts while its session shows signs of life, and never longer than the project's maximum hold (8 hours by
default):

- **A Claude Code, Codex, or SDK session** sends a heartbeat every 30 seconds. Its claims last the lease time after
  the last one (10 minutes by default), so a crashed laptop frees its parts within minutes.
- **A chat session** (Claude, Cowork, ChatGPT) has no heartbeat. Its claims on documents, datasets, and questions
  last 60 minutes by default after the last call, and each call renews them; ten minutes before the end, the next
  answer warns the agent.
- **A work item's lock** belongs to the person, not the session, and lasts 8 hours by default, renewed by any work
  on the item.

baton decides every time on the database's clock, never on a computer's, so two laptops with different clocks get
the same answer.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/claim-states-dark.svg">
  <img src="../architecture/diagrams/claim-states-light.svg" alt="A request is granted, queued or denied; a waiting request is granted when its conflicts end; a granted claim renews in place and ends released, expired, transferred by an accepted handoff, or broken by a lead." width="100%">
</picture>

## Waiting in line

A request that conflicts can wait. Up to 50 requests wait for one part, in the order they came, for 30 minutes by
default (1 minute to 8 hours). When the holder releases the part, the first one in line gets it at once.

## Fencing: an ended claim cannot be used by mistake

Every grant draws a fencing token, a number that only grows. Every change made under a claim carries the claim and
its token. When the claim has ended, or moved to someone else in a handoff, the old token is refused with
`claim-no-longer-held`, and the answer names who holds the part now. An agent that paused for an hour therefore cannot
overwrite the work of the person who took the part over.

## Breaking a claim

A maintainer of the project or an admin can break someone else's claim, with a reason of 10 to 500 characters that
the holder reads. When the holder's session is active, the break must be confirmed first. A refused break is
recorded too.

## Why claims work this way

- **One server decides.** Every grant happens in one PostgreSQL transaction under a lock per scope, so two replicas
  never grant the same part twice.
- **Leases instead of promises.** A person who closes the laptop never has to remember to release anything.
- **Advisory where baton cannot enforce.** baton cannot stop a save in Word, so it says so, and tells everyone the
  truth about who works on what.

## See also

[Handoffs](handoffs.md) · [Live](../reference/console/live.md) · [Work together](../work-together.md) ·
[Claims design](../architecture/claims.md) · [ADR 0005: lease model](../adr/0005-lease-model-and-grant-serialization.md) ·
[ADR 0040: claims in chat sessions](../adr/0040-non-file-claims-in-chat-sessions.md)
