# Traceability

This page explains how baton answers "who and what made this result?": the trace graph, which links every result to
the work, the people, the agents, and the sources behind it, in the terms of the W3C PROV standard.

## The trace graph

Every fact baton records adds links to one graph, in the same transaction as the fact. A link always goes from a
node to another, and you can walk it both ways: up, to what a result came from, and down, to what came of it.

A node is a typed reference: a result (`result:res_…`), a work item (`item:RS-…`), a plan or one of its requirement
anchors (`plan:P-…#2`), a session, a device, a commit (`commit:3cff637466e3`), or a cited source outside baton (a
web page or a DOI).

| Link | From, to | What it says |
| --- | --- | --- |
| `wasGeneratedBy` | A result, to the activity, step, or session that made it | Where it came from |
| `used` | An activity or a step, to the plan, requirement, result, or item it used | What it worked from |
| `wasAssociatedWith` | An activity or a session, to its agent | Which agent did the work |
| `actedOnBehalfOf` | An agent or a service account, to its person | For whom |
| `wasAttributedTo` | A result, to its person | Who answers for it |
| `wasDerivedFrom` | A result, to an earlier result | A rewrite or a new version |
| `wasInformedBy` | An activity or a session, to a handoff | The context it started from |
| `baton:cites`, `hadPrimarySource` | A finding, to its citations and to the sources they quote | What a finding rests on |
| `wasQuotedFrom` | A citation, to the result or the web page it quotes | Where the quoted passage came from |
| `baton:decides`, `baton:retracts` | A decision, to the run, item, or project it decides; a retraction, to what it withdraws | Why the work changed course |
| `baton:checks`, `baton:approves` | A check or an approval, to what it checked or approved | The evidence and the sign-off |
| `baton:carries` | A handoff, to the claims, items, and runs it passed on | What changed hands |
| `baton:ranOn` | A session, to its device | Where the work ran |

## Walk it

- **In the console,** open **History**, then a result: its trace shows the links up, down, or both.
- **From a terminal:**

  ```bash
  baton trace item:RS-iiazfpdmdxz0 --direction both --hops 2
  ```

  `--hops` takes 1 to 5 links per walk.
- **From an agent:** `baton_trace`, with the same node and direction.

Older sessions' details are personal data: an auditor or admin reads them with a reason, which the journal keeps.

## Why PROV

PROV is the W3C's model for provenance: entities, activities, and agents. Naming baton's links in its terms means a
trace exported from baton reads the same way in other provenance tools, and the questions an auditor asks (who made
this, from what, for whom) each have one link that answers them.

## See also

[History](../reference/console/history.md) · [The journal](journal.md) ·
[ADR 0012: traceability in PROV terms](../adr/0012-traceability-in-prov-terms.md) ·
[ADR 0032: results, findings, citations, and checks](../adr/0032-results-findings-citations-and-checks-of-every-kind.md)
