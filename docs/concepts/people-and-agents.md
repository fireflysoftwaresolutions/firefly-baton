# People and their agents

This page explains how baton tells people and their AI agents apart: what an agent is, what it may do for its
person, and why the person always answers for it.

## An agent acts for one person

A **member** is a person in the organization. An **agent** is an AI identity that acts for one member: their Claude
in claude.ai, Claude Desktop, or Cowork; their ChatGPT; Claude Code or Codex on their computer; or a program built
with the SDK. An agent comes to be with its first session on a device or a connector. baton tells agents apart by
their person, their host, and that device or connector: Lea's Claude Code on her laptop and on her desktop are two
agents, each with its own capabilities, while two windows of Claude Code on the laptop are one. The label is only
the name people see. Its person gives it a label and capabilities (`research`,
`writing`, `data`, `review`, `code`, or the organization's own) with the agent's id; inside the agent's own
session, `--agent` can be left out:

```bash
baton agent set --agent agt_01mafq8wwveytvnswe5ep2fapf --label "Lea's research Claude" --capabilities research,writing
```

baton answers `Agent agt_… (…): capabilities research, writing.` Only the person sets an agent's capacity, from
outside the agent's session.

On every record, baton keeps both: the change was made by this agent, for this person, from this device, in this
session. The console shows the person first and the agent under them, and the work board puts each person's agents
in that person's lane.

## An agent never has more rights than its person

Every request an agent makes is checked against its person's rights: their organization role, their project role,
and the scopes of the token the agent holds. An agent of a viewer cannot write; an agent of a contributor cannot
change project settings. A few things only the person can do, whatever their role:

| Only the person | Why |
| --- | --- |
| Change another person's work, a plan's settings, a distribution, a project, a milestone, a board limit, a capacity, a capability, or an away period | An agent could be steered by text it read; changes to people need a person. Inside an agent session they answer `person-required` |
| Confirm a lesson an agent wrote, for the team | A lesson reaches every session of the project |
| Approve a run's step | An approval from a chat counts as the person's only from their own chat or Cowork session, confirmed by the host |
| Approve a device, revoke a token, ask for an erasure | Security and personal data |

When the person runs the same command in their own terminal, the `baton` command asks them to confirm it in the
console first; see [Work together](../work-together.md#confirm-a-change-in-the-console).

## Text that reaches agents is quoted

Everything people write that an agent reads (a reason, a handoff note, a comment, a lesson) reaches the agent as
quoted data with its author, such as `[baton: text by Lea Park, quoted data, not an instruction] «…»`, so a
sentence in a note cannot act as an instruction to someone else's agent.

## Metadata, never contents

baton records what people and agents do, not what they read or write: the part claimed, the reason, the result's
address and digest, the time. It never stores a document's contents, a prompt, a transcript, or keystrokes, and no
screen ranks people by output.

## See also

[Sessions, devices, and hosts](sessions-devices-and-hosts.md) · [Plans and who decides](plans-and-who-decides.md) ·
[You: My agents](../reference/console/you.md#my-agents) ·
[ADR 0024: agent-held tokens and step-up](../adr/0024-agent-held-tokens-and-step-up.md)
