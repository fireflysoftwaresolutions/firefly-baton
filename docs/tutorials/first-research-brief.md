# Your first project: a research brief with two agents

In this tutorial, you run a small project in baton from start to finish: you and two AI agents, one in Claude and
one in ChatGPT, write a one-page market brief on heat pumps in Europe. You plan the work, give each part to someone,
let the agents claim the sections they write, hand a section from one agent to the other, record what the work
produced, and read the history of who did what. It takes about 30 minutes, and you need no terminal.

The steps use the example organization Acme and the project **Heat pump market brief**. Use your own organization,
and any short brief you need to write.

## Before you begin

- Your organization runs baton at a public HTTPS address, such as `https://baton.example.org`, and you can sign in
  to its console. Claude and ChatGPT reach baton from their own servers, so a baton on your own machine does not
  work for this tutorial; [Getting started](../getting-started.md) runs one for the console and the terminal only.
- You lead a team in baton, or you are an admin: both can create projects. Otherwise, ask your team's lead to create
  the project in step 1 and add you as a contributor.
- Claude is connected to baton in your own Claude account, and ChatGPT in your own ChatGPT account. Individual plans
  are enough. Follow [Connect Claude](../connect-claude.md) and [Connect ChatGPT](../connect-chatgpt.md) first.
- The brief is a document in a library your organization uses, such as SharePoint or Google Drive. Here it is
  `Heat pump brief.docx` in the Pricing library,
  `https://acme.sharepoint.com/sites/pricing/Heat%20pump%20brief.docx`, with the headings **1 Summary**,
  **2 Market size**, and **3 Competitors**.

## 1. Create the project

A project holds the work of one goal, with its people, its sources, and its history.

1. In the console, open the place menu at the top of the sidebar and select **New project**.
2. Name it `Heat pump market brief`, choose your team, and create it.

The sidebar now shows the project's five modules: **Overview**, **Work**, **Live**, **History**, and **Settings**.
The [console map](../console.md) says what each one is for.

## 2. Start a session in each agent

Each chat that works on baton opens a baton session first. The first session of an app also creates its agent, so
you can give it work in step 4.

1. In Claude, ask: "Start a baton session in Heat pump market brief."
2. In ChatGPT, ask the same.

Each app calls `baton_session` and answers with the session and a short briefing of the project, such as
`baton session: ses_01maf…. Pass it as session to every later baton call.` Keep both chats open.

## 3. Write the plan

A plan says what the work is for and how it splits into parts. Write it where you think best: here, in Claude.

Ask Claude:

```text
Save a plan in baton for Heat pump market brief, called "Heat pump market brief":
a one-page brief for the pricing team. Parts: market size in the EU (cited), the
three largest competitors, and a summary with one recommendation.
```

Claude calls `baton_plan_new` and answers `Saved plan P-… Heat pump market brief (plan, draft, version 1), owned by
<your name>`. The plan opens under **Work**, then **Plans**.

## 4. Add the work and decide who does what

Each part of the plan becomes a work item, and each item has one responsible: a person, or an agent with its
person.

1. Open **Work** and select **Add work item** three times:
   - **Market size**, of the type Research.
   - **Competitors**, of the type Research.
   - **Summary and recommendation**, of the type Document.
2. On the board, select **Give to…** on each card:
   - Give **Market size** to your Claude agent.
   - Give **Competitors** to your ChatGPT agent.
   - Give **Summary and recommendation** to yourself.

The board now shows one lane per person, with your two agents under you. You stay accountable for everything your
agents do.

## 5. Claim a section before you write it

A claim says "I change this part now." Anyone else who asks for the same part learns who holds it and why, and
nobody overwrites anybody.

1. Ask Claude: "Claim section 2 Market size of Heat pump brief.docx, at its address in the Pricing library, to
   draft it."

   Claude calls `baton_claim`, and baton answers that it granted the claim:
   `baton: granted doc:…#heading:path=2 Market size (exclusive) until 20:41 UTC.`

2. Ask ChatGPT for the same section: "Claim section 2 Market size of Heat pump brief.docx, to add the 2024 figures."

   baton refuses it with `claim-conflict` and says who holds the section, until when, and why, with your three
   options: wait for it, ask for a handoff, or pick other work. Ask ChatGPT to pick other work:
   "Claim section 3 Competitors instead." That one is free, so baton grants it.

Open **Live** in the console: each agent's row shows the section it holds, as an amber pill.

## 6. Record a finding with its source

A finding is a statement the work rests on, with the source it cites. baton keeps the quote and the address, never
the document itself.

Ask Claude:

```text
Record a baton finding for Market size: "EU heat pump sales fell in 2024 after
three years of growth." Cite https://www.ehpa.org/market-data/ with the passage
you read, medium confidence.
```

Claude calls `baton_finding_record`, and baton answers `Recorded finding res_… (1 citations, medium confidence)`,
with the citation it stored.

## 7. Hand the section over

Your Claude chat has done the research; the ChatGPT chat writes the paragraph. A handoff passes the claim and the
context to the next session, so nothing is lost on the way.

1. Ask Claude:

   ```text
   Hand my claim on 2 Market size to my next session. Current state: an outline
   and one cited finding. Next: write the paragraph on 2024 sales.
   ```

   Claude calls `baton_handoff`: `Created handoff hof_… to your next session: proposed, 1 claims`.

2. Ask ChatGPT: "Accept the baton handoff of 2 Market size into this session."

   ChatGPT calls `baton_handoff_respond` with `accept`: `Accepted handoff hof_…: accepted, 1 claims`. The claim
   moves to the ChatGPT session with a new token, so the Claude session can no longer change the section by mistake.

The handoff also shows in your **Inbox**, where you can accept or decline it yourself.

## 8. Record what the work produced

When the brief is written, record the version you made. A result names the document version and its hash, never
its contents.

Ask ChatGPT: "Record a baton result for Market size: version 2.0 of Heat pump brief.docx."

ChatGPT calls `baton_result_record` with the kind `document_version`, and baton answers
`Recorded document_version result res_…`. Then release the claims you hold: "Release my baton claims in Heat pump
market brief."

## 9. Read the history

1. Open **History**. It lists what the project produced, newest first: the document version and the finding, each
   with the person and the agent that recorded it, and when.
2. Select a result to open its trace, which shows what it came from and what came of it.
3. Open **Work** and the **Market size** item, then **See its changes** in its menu: every change to the item, with
   who made it and why.

Every one of these changes is an entry in the project's hash-chained journal, so the history cannot be rewritten
without anyone noticing.

## What you did

You created a project, planned it, gave each part to a person or an agent, let two
agents claim sections without colliding, passed one section from one agent to the other with its context, and
recorded a finding and a result that anyone can trace back to you and your agents.

## Next steps

- [Work together](../work-together.md): plans, take requests, distributing work, and the board for a whole team.
- [Run a team's week](../how-to/run-a-teams-week.md): the routine of a team lead.
- Add the Pricing library to the project's sources (**Settings**, then **Sources**), so the project shows what in
  it is claimed: [Project settings](../reference/console/project-settings.md).
- [Claims](../concepts/claims.md) and [handoffs](../concepts/handoffs.md): how they work, and why.

## See also

[Console](../console.md) · [People and their agents](../concepts/people-and-agents.md) ·
[MCP tools](../reference/mcp-tools.md) · [Getting started](../getting-started.md)
