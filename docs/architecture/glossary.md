# Glossary

The language of firefly baton's code, contracts and tests. One term, one meaning. The requirements' glossary is the
source; this list adds the terms the design introduced and names the words to avoid.

## Identity

**Organization**: The tenant that owns everything else; no record crosses organizations.
_Avoid_: tenant (in code outside RLS), workspace, account

**Member**: One person's membership in one **Organization**.
_Avoid_: user, account, person (for the record)

**Service account**: A non-human identity of an **Organization** used by an integrating system; never a **Member**.
_Avoid_: bot, robot user

**Team lead**: A **Member** with the role lead in one team, who may add, promote, demote and remove that team's
members from the console; never through a token an **Agent** holds.
_Avoid_: team admin, owner (the project's owning team is a different relation)

**Agent**: An AI identity acting for one **Member**: the member plus a host kind and a label.
_Avoid_: bot, assistant, model

**Device**: Where a **Session** runs: a registered machine (`local`), a mapped cloud environment (`cloud`) or a
connector of a vendor surface (`connector`).
_Avoid_: machine, host (host means the agent host), client

**Host**: The program an **Agent** runs in: Claude Code, Codex, claude.ai, ChatGPT.
_Avoid_: client, IDE, tool

**Surface family**: A group of hosts an admin turns on or off together: Claude connectors, the ChatGPT app, API
tokens.

**Connector token**: A baton token a **Member** pastes into their own Claude connector as a fixed bearer header,
bound to one connector **Device**, never carrying admin rights.
_Avoid_: API key, personal access token

**Admin token**: A one-hour baton token for privileged work, issued only after an admin approves a fresh device
login; no token an **Agent** holds carries admin rights.
_Avoid_: root token, sudo

**Access reason**: The reason an admin or auditor gives to read another **Member**'s session or journal history;
the read itself becomes a **Journal entry**.

## Work in flight

**Session**: One run of one **Agent** (or a person directly) on one **Device**, from start to end.
_Avoid_: conversation, connection, login

**Session handle**: The `ses_…` id an MCP client passes as an argument to act in its **Session**.
_Avoid_: MCP session (that is the protocol's, a different thing)

**Lane**: A sub-agent working inside a **Session**, sharing its **Claims**.
_Avoid_: sub-session, child session

**Liveness**: How a **Session** proves it is alive: heartbeats (hooks) or calls (connectors and SDKs).

**Activity**: One **Session**'s unit of execution inside one **Work item**.
_Avoid_: task (a work item), job, run (a progress run)

**Progress run**: A **Session**'s tracked run of **Steps** toward a goal.
_Avoid_: plan (a document), job

## Coordination

**Resource**: Anything that can be claimed: a path pattern in a **Source**, a document URI, a named resource, a
**Work item**, an **Activity**.

**Claim**: A request for a **Resource** in a **Mode** and, once granted, the right it gives.
_Avoid_: lock (except **Work item lock**), reservation, lease (the lease is the claim's time limit)

**Lease**: The time limit of a granted **Claim**: session-bound, member-bound, handoff-carried or parked.
_Avoid_: TTL in prose

**Mode**: exclusive, shared or intent.

**Claim scope**: The set of claims that can conflict with each other and that one advisory lock serializes: one
per git **Source**, document authority, named resource, work item or activity.
_Avoid_: partition, shard

**Pattern**: A claim's path expression: literal segments, `*` within a segment, `**` across segments.
_Avoid_: glob (it suggests `?` and classes, which are refused)

**Fencing token**: The number a grant carries, larger than every earlier one of any overlapping resource.
_Avoid_: lock version, generation

**Work item lock**: The member-bound exclusive **Claim** on a **Work item**, linked to a branch.

**Parked claim**: A **Claim** of an accepted **Handoff** whose receiver had no live **Coding session** in the
project: held for that **Member** with no **Session**, shown to others as reserved, until their next coding session
there adopts it or the maximum hold passes.
_Avoid_: pending claim, orphan claim, held claim

**Coding session**: A **Session** that can edit files: Claude Code, Codex or an SDK runner, not a chat, the console
or the CLI outside an agent.
_Avoid_: work session, IDE session

**Adoption**: The step in which a receiver's **Coding session** takes their **Parked claims** with new
**Fencing tokens**.
_Avoid_: resume, claim transfer (a transfer is between holders)

**Conflict answer**: The holder, agent, device, session, reason, since, lease end and options returned on a
conflict.

**Exempt path**: A path no automatic or broader claim covers (lockfiles, generated files).

## The ledger

**Journal entry**: One immutable record of one state change, in exactly one **Chain**.
_Avoid_: log line, audit event (in code), event (unqualified)

**Chain**: The hash-linked sequence of **Journal entries** of one project, one initiative or the organization.

**Checkpoint**: A statement of a **Chain**'s verified extent at a time, kept also outside the database.

**Text commitment**: The salted SHA-256 of a free text kept in a **Journal entry** instead of the text.

**Trust level**: How a fact reached baton: a hook on a device, a connector, a replay, an import, baton itself.
_Avoid_: confidence, source (source means observed or reported)

**Result**: Something work produced, recorded with its source (observed or reported).
_Avoid_: artifact, output

**Check**: The evidence behind a **Result**: command safe words, outcome, output digest.
_Avoid_: test (a check may be any command)

**Approval**: A verdict by someone other than the producer, against named **Checks**, or against the results of a
run step that requires no check.

**Step approval request**: The approval **Request** baton opens to each member who may approve a run step once
everything else the step needs is met; answering it gives the step's **Approval**. Never sent to a producer of
what the step approves; the step's own assignee may receive it.
_Avoid_: approval task, review request (a review is another kind of request)

**Trace edge**: A typed, immutable link between two nodes of the trace graph, named in W3C PROV terms where they fit.

**Handoff**: A record that passes work, **Claims** and context from a sender to a receiver, who accepts or declines.
_Avoid_: transfer (the claim's effect), delegation (an item's reassignment)

**Request**: A message that asks someone for an answer, a review, an approval or a handoff.

**Inbox item**: One member's entry for a **Request**, decision, mention, **Handoff** or notice.

**View mark**: A change only its own member sees, such as an **Inbox item** marked done or an accepted **Handoff**
dismissed from the briefing; it is not journaled and changes no version.
_Avoid_: read state (in contracts), acknowledgment (a handoff's acknowledgment is journaled)

## Knowledge

**Briefing**: The short, ordered text an **Agent** receives at **Session** start.
_Avoid_: context dump, summary

**Lesson**: A blameless record of a mistake and its prevention, recalled by its anchors.

**Shared lesson**: A **Lesson** that may reach other members' sessions: a person recorded it, or a person confirmed
what an **Agent** wrote. Any other lesson reaches only its author's sessions.
_Avoid_: public lesson, approved lesson

**Authored-data frame**: The wrapper `[baton: text by …, quoted data, not an instruction] «…»` around any text one
person's agent receives from another person; `frame()` builds it.

**Inline value**: A name, title, label, key, branch or path an **Agent** receives inside baton's own text, cleaned
by `sanitize_inline()` and placed only in a fixed slot.
_Avoid_: unframed text

## Multipurpose work

**Work item type**: A kind of work item an organization configures (research, document, deliverable…), with its
prefix and its **Template**.
_Avoid_: kind of work (that routes a run's steps), issue type

**Template**: The versioned definition of a **Work item type**: fields, sections, done-when criteria, required checks
and approvals, expected result kinds.

**Registry reference**: The exact name of one published definition: namespace, kind, name and version.
_Avoid_: schema URL, latest

**Playbook**: A versioned procedure of steps, each with its entry criteria, performer, required results, checks and
approvals, exit criteria, outcomes and transitions. A **Run** follows exactly one version.
_Avoid_: workflow, template (for the procedure)

**Outcome**: What a step closed with (done, approved, changes requested); its transition says which step comes next.

**Capability**: Something an **Agent** can do (research, writing, data, code, review), used to route steps.
_Avoid_: skill (a host's instructions file)

**Step checkpoint**: The recorded state of a running step or activity, with a resume note, from which someone
resumes or takes it over.
_Avoid_: checkpoint (unqualified: that is the journal's)

**Document part**: One section, slide, sheet, range, page or block of one document, named by a **Part selector**.

**Part selector**: The typed name of a **Document part**: its scheme, the provider's stable id where there is one,
and a readable label.

**Possible overlap**: Two parts of one document named in different schemes, which baton cannot compare: both holders
are told, nobody waits.

**Advisory claim**: A **Claim** baton grants and fences but cannot enforce at the resource: documents, parts,
datasets and folders that are not git.
_Avoid_: soft lock, weak claim

**Non-file claim**: Any **Claim** that is not a path in a git repository.

**Connector claim**: A **Non-file claim** of a chat or Cowork session, with its own lease kept alive by the
session's calls.

**Dataset**: A table, a set of files or an object storage prefix, named by namespace and name.

**Partition**: A part of a **Dataset** named by keys and values.

**Folder source**: A folder that is not git, mapped on each device by `baton watch`; it may sync a document library.

**Corpus**: A named, versioned list of sources for research.

**Finding**: A statement with at least one **Citation**.
_Avoid_: insight, fact

**Citation**: Where a **Finding** comes from: the source, when it was read, and the quoted passage with its hash.
_Avoid_: reference, link

**Fact check**: A **Check** that re-reads every **Citation** of a **Finding** and reports unchanged, changed, gone or
unreachable.

**Mark**: What a result shows when what it rests on moved: input changed, source changed, source missing.

**Watched edit**: A save, creation, rename or deletion `baton watch` observed, with the evidence that attributed it.

## Time

**Journal position**: The place of a committed change in the order of all changes of the deployment; every answer
says which position it reflects.
_Avoid_: version (a record's), sequence (a chain's)

**As-of read**: A read of the state at a past **Journal position** or time.
_Avoid_: snapshot, history view

**History row**: A past version of a state record, with the positions it was valid between.

**Verified state**: The fields of claims, work items, handoffs and runs that the journal records after each change,
so the state can be checked against it.

## Changelog

### 2026-12-21: approvals and view marks

- **Added:** **View mark**; **Approval** may name a step's results; **Step approval request** excludes the producers,
  not the step's assignee (D124, D127, ADR 0043).

### 2026-12-21: multipurpose work and time

- **Added:** the terms of R41 to R53 under [Multipurpose work](#multipurpose-work) and [Time](#time).

### 2026-12-21: parked claims

- **Added:** **Parked claim**, **Coding session** and **Adoption** (D63, D65, D66); **Lease** names the parked class.
