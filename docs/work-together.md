# Work together

This guide shows how a team shares one piece of work in baton: who does what, how people take and hand on work,
and how everyone claims a part of a document, a sheet, a dataset, or a file before changing it.

The examples use the demo organization of [Getting started](getting-started.md): the plan **EU fee launch plan**
(`P-…` ids are the demo's; yours differ), owned by the team lead Lea Park, holds the research, writing, data, and code
items of the EU fee launch. Each step works the same from a chat (Claude or ChatGPT call baton's tools), the console,
or the `baton` command. The commands below assume you ran `baton login`.

## Decide who does what in a plan

A plan holds the work for one goal. Each item and each step of a run has four roles:

| Role | Who | What it means |
| --- | --- | --- |
| Responsible | One person, one agent with its person, or a team until someone takes it | Does the work |
| Accountable | One person | Answers for it, is told when it moves, decides requests to take it |
| Consulted | People, teams, or agents | Are asked for input; never block a change |
| Informed | People, teams, or agents | Are told of changes; an item's informed are its watchers |

See who does what, with each person's agents under them:

```bash
baton plan work P-iiab95a04tch
```

The console shows the same under **Plans**, then the plan, on its **Who does what** tab. The plan's owner adds and
removes work, and chooses whether its unassigned work is open to take:

```bash
baton plan add P-iiab95a04tch DOC-iiab92pio3c1 --reason "The market size section is part of the launch."
baton plan set P-iiab95a04tch --open-to-take on --reason "Anyone in EU fee launch may take the open sections."
```

To give a unit to someone, or to change its accountable, consulted, or informed:

```bash
baton work assign DOC-iiab92aqj10l --to mbr_01maes13ajesj84j16ky8f9awx --reason "Tom writes the recommendation."
```

Name a person by their `mbr_` id or as `me`, an agent by its `agt_` id, and a team by its name. An agent can change
its own and its person's work; a change to another person's work answers `person-required` and names the console
page where that person makes it.

## Take work

When you see work nobody does, or work you are better placed to do, take it:

```bash
baton work take DOC-iiab92aqj10l --note "I can write it this week."
```

baton gives it to you at once when nobody holds it and the plan is open to take (`You have DOC-… now.`). Otherwise it
asks whoever decides: the unit's accountable, else the plan's owner, else a maintainer, skipping one who is away
(`Asked to take DAT-… (request req_…): Cara Lind has your request. Lea Park is away until Jan 5.`). The decider sees
the request in their inbox and answers it:

```bash
baton work requests
baton work answer req_01maesvsdve8s8wcwccqtmhvgn decline --reason "Ben starts the elasticity model after the volumes."
```

`accept` makes the asker responsible; a decline needs a reason, which the asker reads.

## See the work board

The work board shows a project's items as cards in columns, one per state, with each column's limit:

```bash
baton board --project acme/eu-fee-launch --by person
```

`--by` groups the cards in lanes by `person`, `agent`, `team`, `plan`, `milestone`, or `priority`; `--plan`,
`--team`, or `--mine` change the scope. Grouped by plan, milestone, or priority, each card's line names its lane
too, then its own holder: a team, a person, a person's agent, or `Nobody yet`. Grouped by plan, the cards of every
plan you may not see share one lane, **Unknown plan**, and those cards name no plan, so the board never tells you
that a hidden plan exists. In the console, open **Work** for a project, or the board of your own work from the
**Now** group. Move a card to another column or person:

```bash
baton board move DOC-iiab92aqj10l --event start
```

A lead sets the work-in-progress limits; going over a limit warns and never refuses:

```bash
baton board limits --project acme/eu-fee-launch --set in_progress=4
```

## Distribute a plan's open work

The plan's owner can propose who takes each unassigned unit, by hand, by capability, by availability and load, or by
both:

```bash
baton plan distribute P-iiab95a04tch --by capability,load
```

The preview lists each unit with its proposed person or agent and why (`has research; free capacity 2`), and changes
nothing. Apply it as previewed:

```bash
baton plan distribute P-iiab95a04tch --by capability,load --apply --reason "Source reviews go to whoever has research capacity."
```

baton refuses to apply a preview whose inputs changed since, and shows a fresh one. People set their own capacity and
away days, so a distribution never proposes work to someone who is away:

```bash
baton me capacity 4
baton me away add 2027-02-01 2027-02-05 --note "Conference week"
```

## Claim a part before you change it

A claim says that you, or your agent, change a part of the work now. Anyone else who asks for an overlapping part
learns who holds it, since when, why, and until when, with three options: wait in line, ask for a handoff, or pick
other work.

| What you change | What you claim | How |
| --- | --- | --- |
| A section, a slide, a sheet range, or a page of a document | The document part | Ask your chat agent: "Claim section 4 Recommendation of EU fee report.docx." It calls `baton_claim` |
| A whole document or sheet | The document | The same, naming the document |
| A dataset or a partition of it | The dataset | Ask your agent to claim `sales.orders`, or one partition of it |
| Files in a synced folder, such as SharePoint, OneDrive, or Google Drive on your computer | Paths or patterns of the folder | Map the folder once with `baton watch add`, then claim from inside it with `baton claim` |
| Files in a git repository | Paths or patterns | Claude Code and Codex claim each file before they edit it; you claim by hand with `baton claim` |

Claims on documents, sheets, datasets, and folder paths are advisory: baton grants and orders them, and every agent
and person who asks baton sees them, but baton cannot lock the file in SharePoint or Google Drive. Chat sessions keep
their claims alive with each call, and give them up when they end.

For files in a synced folder, map the folder on your computer once, then see who holds a file and claim from inside
the folder (here Pricing share, the demo's folder source of EU fee launch, synced to `~/Pricing`):

```bash
baton watch add "Pricing share" ~/Pricing --project acme/eu-fee-launch
cd ~/Pricing
baton who drafts/de-interviews.md
baton claim 'drafts/**' --reason "Finish the DE interview notes."
baton release clm_01maj5pxwfe7frcn5kzjw36jdb
```

Patterns are relative to the folder's root. To have baton also record your saves there and warn you when a file you save
is someone else's claim, see [Watch a shared folder](how-to/watch-a-shared-folder.md).

For files in a repository, from a clone of it (here the Payments repository, the demo's code project):

```bash
baton claim 'docs/**' --reason "Update the refunds guide."
baton who docs/refunds.md
baton release clm_01maeszfske1at0w9nj1thf08c
```

`baton who` and `baton check` exit with code 3 when another session holds a path, yours or someone else's. Your live
claims, with their tokens, are in `baton status`.

## Hand work over

A handoff passes claims, items, and runs to a teammate, or to your own next session, with up to five context notes:
the current state, the next steps, decisions, open questions, and gotchas.

From a chat, ask your agent: "Hand 4 Recommendation to Lea Park. Current state: an outline and two sources. Next:
write the final paragraph and cite the ECB survey." It calls `baton_handoff` with the claim on that section.

From the terminal, hand items and the claims your device holds to a member:

```bash
baton handoff --to mbr_01maes13ajesj84j16ky8f9awx --item DOC-iiab92pio3c1 \
  --state "Reviewed once; two comments open." --next "Answer the comments and submit for review."
```

The receiver sees it in their inbox and the briefing of their next session, and answers it:

```bash
baton handoff ls
baton handoff show hof_01maesx6wae72sj6v8v7e5j0ye
baton handoff accept hof_01maesx6wae72sj6v8v7e5j0ye --park
```

Accepting moves the items to the receiver and gives the claims new tokens: `--session <ses_ id>` hands them to one
of your live sessions, and `--park` keeps them for your next session in the project. With neither, baton chooses the
session, as [Where accepted claims go](concepts/handoffs.md#where-accepted-claims-go) explains. In the console, open
the handoff in **Inbox**, and accept or decline it there. A decline needs a reason, which the sender reads:

```bash
baton handoff decline hof_01maes1bc7eyw9r94227m4qwdw --reason "Ana keeps the interview notes until Friday."
```

## Confirm a change in the console

Some changes need you as a person, not your agent: changing another person's work, a plan's work or settings, a
distribution, an answer to a take request, a project, a milestone, a board limit, a capacity, a capability, or an
away period. Inside an agent session, such a command refuses and prints the console page and the command to run in
your own terminal.

When you run it in your own terminal with your device token, the CLI asks you to confirm it:

1. It prints `Confirm in the console: <page> (expires <time>)` and opens the page in your browser (`--no-browser`
   prints it only).
2. The page shows the device, the time, and what the request changes. Approve or decline it.
3. On approval the CLI sends the same request again and prints the answer. A decline, or no answer within 5 minutes,
   changes nothing, and the CLI exits with code 2.

A confirmation is good for that one request, once. An admin token from `baton login --admin` needs none.

## See also

[Command reference](cli.md) · [Console](console.md) · [Connect Claude](connect-claude.md) ·
[Glossary](architecture/glossary.md) · [ADR 0044: plans decide who does what](adr/0044-plans-decide-who-does-what.md)
