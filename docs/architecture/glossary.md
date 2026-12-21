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

**Approval**: A verdict by someone other than the producer, against named **Checks**.

**Trace edge**: A typed, immutable link between two nodes of the trace graph, named in W3C PROV terms where they fit.

**Handoff**: A record that passes work, **Claims** and context from a sender to a receiver, who accepts or declines.
_Avoid_: transfer (the claim's effect), delegation (an item's reassignment)

**Request**: A message that asks someone for an answer, a review, an approval or a handoff.

**Inbox item**: One member's entry for a **Request**, decision, mention, **Handoff** or notice.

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

## Changelog

### 2026-12-21: parked claims

- **Added:** **Parked claim**, **Coding session** and **Adoption** (D63, D65, D66); **Lease** names the parked class.
