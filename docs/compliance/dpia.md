# Data protection impact assessment: firefly baton v1 (draft)

A draft data protection impact assessment (DPIA, GDPR article 35) for an organization that deploys firefly baton
v1 for a team. It describes the processing, tests its necessity and proportionality, assesses the risks to the
people whose data baton holds, and lists the measures that reduce them. The organization completes the fields
marked _to fill in_, has counsel answer [Questions for counsel](#questions-for-counsel), and signs it off before
any rollout beyond a single developer (the product owner's v1 gate, NFR-11).

- **Status:** draft for review; not legal advice.
- **Prepared by:** Compliance reviewer (Persephone), 2026-12-21. Security measures reviewed by the Security
  engineer (The Keymaker).
- **Sources:** [overview.md](../architecture/overview.md), [data-model.md](../architecture/data-model.md),
  [ADR 0016](../adr/0016-personal-data-erasure-and-retention.md), [ADR 0023](../adr/0023-individual-plans-only.md),
  [threat-model.md](../security/threat-model.md), [controls.md](../security/controls.md), the requirements v3
  (R9, R36, R38, NFR-10, NFR-11) and the product owner's review (D13, D21, PO-2 to PO-4).
- **Companion documents:** [processing-notice.md](processing-notice.md), [member-guidance.md](member-guidance.md),
  [controls.md](controls.md).

| Field | Value |
| --- | --- |
| Controller | _to fill in_ |
| Owner of this assessment and sign-off date | _to fill in_ |
| Data protection officer's opinion (article 35(2)) | _to fill in, or "no DPO appointed"_ |
| Workers' representatives informed or consulted, and when | _to fill in (see Q1)_ |
| Review date | 12 months after sign-off, or earlier when a surface family is turned on or a next-release feature ships |

## Why a DPIA is needed

baton observes, continuously and systematically, how employees and contractors work: when their sessions start
and end, which files and tasks they and their agents touch, how long they are active. That is systematic monitoring
in an employment context, which the European Data Protection Board's criteria and national lists (in Spain, the
AEPD's list of processing that requires a DPIA) treat as likely high risk. Two further factors apply: colleagues'
data is disclosed to AI vendors under consumer terms, and the journal is designed never to forget except by
retention.

## The processing

**Nature.** A self-hosted coordination service: one organization per deployment, a PostgreSQL 17 database, a
Keycloak identity provider, a web console, a CLI with hooks on members' machines, and an MCP server reached by
Claude and ChatGPT. Every state change is a hash-chained journal entry. Full inventory:
[processing-notice.md, What baton records](processing-notice.md#what-baton-records).

**Scope.** Up to 200 members, 300 live sessions, about 30 million journal entries a year (v1 scale, D24). Data
subjects: members (employees, contractors), placeholder identities from an imported devkit history, and people
named in free text. No special categories (article 9) are collected; free text could contain them if a person
writes them, which the usage policy forbids.

**Context.** Members work in an employment or service relationship with the controller, so their consent is not a
reliable basis. Members use AI agents on their own individual Claude or ChatGPT plans (R40), so those vendors
receive data under consumer terms. Members may reasonably expect coordination data to be shared within the team,
and not expect it to be used to judge their productivity.

**Purposes.** Coordination of people and agents; a tamper-evident record of work; security; work management; each
member's own time and estimates; import of the devkit history; answering data protection requests. Excluded:
performance measurement, ranking, working-time control, attendance records.

**Data flows.**

| From | To | What | Control |
| --- | --- | --- | --- |
| Member's device (hooks, CLI) | baton server | Session events, paths, claims, commit SHAs, text the member writes | TLS; device and session tokens in the OS credential store; payload allowlist, no contents (R9.7) |
| Browser | baton server | Console actions | Backend-for-frontend cookie session, CSRF header, strict CSP |
| Vendor clouds (claude.ai, Claude Desktop, ChatGPT) | baton server | MCP tool calls on the member's OAuth grant or connector token | Surface families off by default (D31); audience-bound tokens |
| baton server | Member's agent, then its vendor | Briefing, conflict answers, tool results: names, paths, item titles, framed free text, plan bodies through MCP | See risk R2 |
| baton server | Keycloak | Sign-in redirects, token validation | Keycloak holds accounts and its own event logs |
| baton server | Backup storage, checkpoint sink | Encrypted backups (all data); chain checkpoints (hashes only) | Separate account; object lock for checkpoints (D38) |
| baton server | Observability backend | Traces, metrics, logs with member ids, never names or text | Redaction filter (C-BE-22) |

## Necessity and proportionality

| Principle (article 5) | How baton meets it | Open point |
| --- | --- | --- |
| Lawfulness | Legitimate interests (article 6(1)(f)) for every purpose but data requests (6(1)(c)); see the balancing below | Q1, Q2 |
| Purpose limitation | Purposes fixed in the notice; the accounting API cannot rank or compare people (R36.2) | The journal and session queries can rebuild a colleague's timeline (gap G-1) |
| Data minimization | Identity limited to name, email, subject, device names (NFR-11); no contents, prompts, transcripts, command lines, keystrokes or screens (R9.7); heartbeat history never stored; device approval keeps the IP country, not the address | Device names default away from personal hostnames (C-BE-05); agent-facing names go to every agent (G-9) |
| Accuracy | Attribution comes from the token, never the payload; records carry trust and source (`reported`, `replayed`, `imported`); corrections are new records | — |
| Storage limitation | Retention per data class (NFR-10, [data-model.md](../architecture/data-model.md#retention-partitions-and-erasure)); journal 13 months by default | The pre-erasure security period is undefined (G-5); observability and Keycloak retention are not set (G-8); imported history restarts its retention at import (PO-2, Q5) |
| Integrity and confidentiality | The security controls of [controls.md](../security/controls.md): RLS per organization, scoped hashed tokens, revocation in 5 s, framing of authored text, ASVS level 2 | Residual risks of the threat model (TM-01, TM-02, TM-05) |
| Accountability | This DPIA, the notice, the record of processing below, the journal of administrative actions | Admin and auditor reads about a specific member are not recorded (G-1) |

**Legitimate interest balancing.** The interests: avoiding collisions between people and agents, knowing who did
what for review and incident response, and securing the service. Necessity: coordination needs to know which
person holds which file now; a pseudonymous or anonymous claim would defeat the warning "Ana's session holds this
file." The impact on members: continuous visibility of presence and activity to colleagues and admins, and
disclosure to AI vendors. The balance holds only with the measures below, in particular D21, the restriction of
per-member history queries (G-1), the purpose commitment, and member guidance on vendor settings. The member can
object (article 21); the organization then weighs the specific case.

**Alternatives considered.** Anonymous claims (rejected: coordination needs a name); device-only identity
(rejected: one person has several devices); keeping no history (rejected: the ledger is a stated purpose);
crypto-shredding per member (rejected for v1, ADR 0016, option D); enterprise vendor plans with a data processing
agreement (ruled out by the developer, R40; this is the main driver of risk R2).

## Risks to members

Likelihood and severity before and after the measures; "residual" assumes the gaps in
[controls.md](controls.md#gaps) marked "before rollout" are closed.

| Id | Risk to the people concerned | Before | Measures | Residual |
| --- | --- | --- | --- | --- |
| R1 | **Monitoring of working time and performance.** A lead, admin or colleague uses session times, active time, presence or journal timestamps to judge how long or when someone works, or to compare people | High | D21: per-member time and agent time only to the member; any figure shown to others covers at least 3 members, otherwise "fewer than 3 people" (R36.2, AC-129, AC-157); no rankings or comparisons; idle after 15 minutes is a state, not a judgment; no heartbeat history; purpose commitment in the notice and usage policy; workers' representatives informed. Needed: G-1 (limit other members' session history and member-filtered journal queries, journal the admin and auditor queries) | Medium until G-1 ships, then low to medium |
| R2 | **Disclosure to AI vendors under consumer terms.** Colleagues' names, device names, paths and free text (and plan bodies, comments, search results through connectors) reach Anthropic and OpenAI as separate controllers, possibly outside the EEA, possibly used for training, retained under the vendor's rules | High | Truthful notice per surface; connector surfaces off by default (D31); `baton_search` and `baton_plan_get` behind the surface switch (D44); framing of authored text; no contents ever; member guidance to turn off training; field-level redaction next release (R38.18). Needed: G-9 for the local hooks | Medium (accepted only with counsel's answer to Q2 and Q3) |
| R3 | **Re-identification after erasure.** A hash or string in the never-changing journal reveals the erased person | Medium | Ids in hashed content; salted text commitments (ADR 0016); salted subject hash. Needed: remove the commit author email hash (G-3, TM-20) and the `user@machine` original actor (G-2) from hashed payloads | Low |
| R4 | **Account takeover or token theft** leads to actions in a member's name | High | Threat model TM-02 to TM-04, TM-13 to TM-15: origin-bound tokens, revocation in 5 s, new-device and new-connector notices, compromised-period annotations | Medium (accepted in the threat model) |
| R5 | **Wrong attribution.** A prompt-injected agent, a replayed buffer or a cloud session records actions the member did not intend, which then reflect on them | Medium | Framing (TM-01); `destructiveHint` confirmations; trust and source on every record; replay never grants back in time; corrections as new records | Low to medium |
| R6 | **Excessive retention.** Data kept longer than its purpose: imported history restarted at import, active intervals for 13 months, backups, logs without a set retention | Medium | Retention per class; backups at most 30 days with erasure re-applied (C-DB-09). Needed: G-5, G-8; a separate, shorter retention for active intervals if counsel finds 13 months too long (Q5) | Low |
| R7 | **Loss of a member's control over their text.** Text a member wrote (status blocks, comments, handoff context) shown to others' agents and vendors; the member cannot take it back once sent | Medium | Text is shown framed and attributed; erasure deletes it from baton; the notice says vendor copies are outside baton's reach | Medium (inherent) |
| R8 | **Pressure to look present.** Visible live presence makes members keep sessions open or avoid idle states | Low to medium | Presence shows state only; no history of states is offered to others; no notifications outside the app in v1, so nothing reaches people after hours (relevant to the right to digital disconnection, LOPDGDD article 88) | Low |
| R9 | **Exposure of people outside the team** through imported devkit history (other `user@machine` identities become placeholders) | Low to medium | The admin reviews and approves the identity map (C-MG-02); placeholders are scrubbed on erasure (C-DB-08). Needed: unmapped identities of non-members are dropped or pseudonymized at import unless the admin keeps them with a reason (G-17) | Low |

## Measures

**Technical, designed in v1:** the controls listed per obligation in [controls.md](controls.md), the security
controls in [../security/controls.md](../security/controls.md), D21 in the accounting API, surface families off by
default, salted text commitments and pseudonymization, retention jobs per data class, erasure that scrubs copies
(C-DB-08) and is re-applied after a restore (C-DB-09), log redaction (C-BE-22).

**Technical, needed before the team rollout:** G-1, G-2, G-3, G-5, G-10 in [controls.md](controls.md#gaps).

**Organizational, the controller's:**

1. A usage policy that states the purposes, forbids using baton records to evaluate performance or control working
   time, forbids special categories in free text, and names who holds the admin and auditor roles.
2. Information to, and where national law requires it, consultation of workers' representatives before rollout (Q1).
3. The processing notice delivered before each member's first sign-in, each version kept.
4. Member guidance on vendor accounts ([member-guidance.md](member-guidance.md)) as part of onboarding.
5. Data processing agreements with the hosting, backup and identity provider hosts (article 28).
6. An erasure runbook: approve in baton, delete the Keycloak user, confirm the backup window, tell the member what
   remains with vendors.
7. A personal data breach procedure: who assesses, who notifies the supervisory authority within 72 hours (article
   33) and the members when the risk is high (article 34); journal verification failures and token compromise
   alerts feed it (G-15).
8. Quarterly review of admin and auditor access and of the surface switches.

## Residual risk and conclusion

With the measures above, the residual risk is **medium**, driven by R2 (vendor consumer terms) and, until G-1
ships, R1. The draft assessment is that the processing may proceed for a team rollout once the before-rollout gaps
are closed and counsel has answered Q1 to Q4. If counsel finds R2's residual risk high, prior consultation with the
supervisory authority (article 36) or turning off the affected surfaces is the alternative; that is for counsel and
the controller to decide.

## Record of processing (article 30)

| Field | Entry |
| --- | --- |
| Name | Coordination and traceability of work by people and their AI agents (firefly baton) |
| Controller and contact | _to fill in_ |
| Purposes | As in the notice |
| Categories of data subjects | Members (employees, contractors); placeholder identities from imports; people named in free text |
| Categories of data | Identity, devices, agents, sessions and presence, coordination and journal records, accounting intervals, free text, inbox, technical logs |
| Recipients | Members and admins of the organization; processors (hosting, backup, identity provider host); AI vendors through members' agents (Anthropic, OpenAI) as separate controllers |
| Transfers outside the EEA | _to fill in: hosting location; vendor entities under members' consumer terms (Q2)_ |
| Retention | As in the notice |
| Security measures | [../security/controls.md](../security/controls.md), [controls.md](controls.md) |

## Questions for counsel

| Id | Question | Why it matters |
| --- | --- | --- |
| Q1 | Is legitimate interest the right basis for each purpose for employees and for contractors, and does national labor law require informing or consulting workers' representatives before rollout (in Spain: Workers' Statute articles 20.3 and 64.5, LOPDGDD article 87.3)? | Basis and rollout steps |
| Q2 | May the organization let colleagues' personal data and project text reach Anthropic and OpenAI through members' individual consumer accounts, with those vendors as separate controllers? Which vendor entity contracts with EEA users, is there a transfer outside the EEA the organization is responsible for, and may the organization require members to turn off training? | Risk R2; R40 rules out enterprise plans with a data processing agreement |
| Q3 | Do client contracts or confidentiality agreements forbid sending client names, paths and project text to consumer AI services? | Not a GDPR question, but it can forbid the same flow |
| Q4 | Erasure scope: must erasure delete every text the member authored, including plan bodies, item descriptions and lessons that are work product, or is it enough to pseudonymize authorship and delete personal text (status blocks, comments, reasons)? Which article 17(3) grounds justify delaying erasure, and for how long? | ADR 0016 deletes all authored text today (G-4); the delay is undefined (G-5) |
| Q5 | Are the retention periods justified: journal 13 months by default, active intervals as long as the journal, and imported history counted from its import date (PO-2)? | Storage limitation |
| Q6 | Must people in an imported devkit history who are not members be informed (article 14), or does article 14(5)(b) apply? | Risk R9 |
| Q7 | Can the commitment "records are not used to measure performance" coexist with using the journal as evidence in a dispute, and how should the notice phrase it? | Notice wording |
| Q8 | In which languages must the notice be given to members? | Transparency (article 12) |
| Q9 | baton makes no inferences and runs no AI model itself; is it outside the EU AI Act's high-risk category for systems that monitor workers (Annex III, point 4)? | Confirms that no AI Act duty applies to baton itself |
