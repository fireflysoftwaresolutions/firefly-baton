# Live

This page describes the console's Live module: who and which agents work right now, what each one holds, and who
waits for it. It shows sessions and claims as they change, within a second.

Everyone opens it before they start a part, to see whether someone holds it. Team leads use it to see who is
active; admins use it to end a stuck session or free a stuck claim.

## Views

| View | Route | What it answers | What you do there |
| --- | --- | --- | --- |
| People | `/projects/:org/:project/live` | Who works here now: each person with their agents under them, the part each holds, and who waits | Open a session's sheet; **End session…** in it |
| In use | `…/live/in-use` | The same moment by document, dataset, or path: what is in use, by whom, who waits, and which claims are stuck ([In use](#in-use)) | Open a part; **Hand it over**, **Ask for a handoff**, **Break claim…** |
| All projects | `/live`, `/live/in-use` | One row per project with who works now and the first wait | Open a project's Live |

The header's status says whether the page is current: **Up to date**, **Reconnecting…**, or **Offline**.

## What you see on a row

- **A session** is one agent's or one person's work in a project, from a chat, Claude Code, Codex, or the `baton`
  command. Its sheet shows the host, the device, the current activity, and its latest status.
- **A claim** is a part someone changes now: a section of a document, a sheet range, a slide, a dataset or one of
  its partitions, a named question, a work item, or files in a repository. The part a person holds shows as an
  amber pill, the baton. Claims on documents and datasets are advisory: baton grants and orders them, and cannot
  lock the file in its library.
- **A wait** is someone in line for a part someone else holds. It shows on the row it concerns.

## In use

The line under the title names what needs you first, then what is in use, in this order:

1. The stuck claim that lapses first: a claim whose holder's session stopped sending heartbeats, such as **Cara's
   claim on src/fees/caps/\*\* lapses at 10:43**, with **, and 1 more lapses** when there are more. It shows only
   for now, never at a past moment, and never for a claim a handoff carries or a parked claim.
2. The first wait, such as **Ben waits for 3 Fees by country**, with **, and 1 more waits** when there are more.
3. The count, such as **6 things in use in 4 sources**, or **in Pricing** when one source holds them all. When
   nobody waits, the line ends with **nobody waits**.

The view switch beside the time control shows **All parts** or **Needs attention**, with the number of parts that
need attention. **Needs attention** lists the parts someone waits for and the parts of stuck claims, each marked
**lapses at** and the time; a part with both counts once. Its address ends in `?show=attention`. When it lists
nothing, it says **Nothing needs attention: nobody waits, and every holder's session is live.** and links to
**Show all parts**. At a past moment it lists that moment's waits only.

A stuck claim's sheet opens with the warning **Its session stopped sending heartbeats**, which says when the
holder's agent was last seen and when the claim lapses by itself. A claim a handoff carries shows no warning: it
follows the handoff, not the session's heartbeats.

## Main tasks

- **Ask for a part someone holds.** **Ask for a handoff** sends the holder a request in their inbox.
- **Hand over a part you hold.** **Hand it over** passes the claim, with context, to a teammate or your next
  session; see [Handoffs](../../concepts/handoffs.md).
- **Free a stuck claim.** In use's **Needs attention** view lists the stuck claims. **Break claim…** ends someone
  else's claim with a reason of 10 to 500 characters, which
  the holder reads. A project's claim rules decide who may break which claims, and whether an active session must be
  confirmed first; see [Claims](../../concepts/claims.md#breaking-a-claim).
- **End a stuck session.** **End session…** in the session's sheet ends it. Before it runs, the dialog lists what
  happens: its claims are released and the first in line gets each part, except claims already in a pending
  handoff, which stay with the handoff; its running activity is marked abandoned; its progress run is kept so its
  person can carry it on; and the person reads your reason in their inbox.

Live assigns nothing and lists no inbox items: to change who does what, open [Work](work.md).

## See also

[Console map](../../console.md) · [Claims](../../concepts/claims.md) ·
[Sessions, devices, and hosts](../../concepts/sessions-devices-and-hosts.md) · [Work together](../../work-together.md#claim-a-part-before-you-change-it)
