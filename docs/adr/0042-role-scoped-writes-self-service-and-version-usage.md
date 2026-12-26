# ADR 0042: Writes that non-admin roles may make, self-service profiles, reads by definition version, step approvals in the inbox

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Security engineer (The Keymaker) on the threats;
  approval: the tech lead (Morpheus). Asked by the UX designer (Sati), the Security engineer and the Product owner's
  review 3 (D113, D114, D115)
- **Applies:** R16.14, R41.5, R42.1, R42.4, R46.1, R48.4, R49.2, R37, D105, D113, D114, D115, D117
- **Amends:** [ADR 0024](0024-agent-held-tokens-and-step-up.md) (which writes need the admin scope),
  [ADR 0033](0033-schema-registry-and-versioned-definitions.md) (withdrawn versions),
  [ADR 0034](0034-playbooks-and-procedures.md) (approvals of steps)
- **Amended by:** [ADR 0043](0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md) (decision 1's
  `putProjectPolicy` and project playbooks, decision 8's `updateAgent` scope, decision 10's approvers and chat path)

## Context

The builders found operations whose contract they could not implement as written:

- `addTeamMember` and `removeTeamMember` say "admin or team lead" but require the `admin` scope, which only an
  admin's fresh console sign-in or an admin token carries (ADR 0024). A team lead who is not an admin can never act,
  so the team lead rule never applies. `publishSchemaVersion` and `withdrawSchemaVersion` have the same defect for a
  project's maintainer, and `putProjectPolicy` for every maintainer.
- `updateMember` says "a member may change their own name and time zone" but requires the `admin` scope.
- `Member.teams` lists `TeamMember` objects, which name the member itself instead of the team.
- `Me.member` is required, so `getMe` has no valid answer for a service account; the server already answers `null`.
- Dynamically registered MCP clients may add an audience mapper, although the `baton-mcp` scope already sets the
  audience.
- The definitions screens (D105) state who a new or withdrawn version affects, which needs counts of the items on a
  template version and the runs pinned to a playbook version; the withdraw dialog names those records.
- The two RFC 9728 discovery documents are served but are not operations of `openapi.yaml`, so the public list of
  the authentication filter cannot be checked against the contract.
- Review 3: sources, corpus entries and an agent's capabilities have no CLI or MCP path (D113); runs pinned to a
  withdrawn playbook version need a stated behavior (D114); a step's approver has no inbox item and no chat path
  (D115).

**Forces.** Requirements: the team lead rule (R16), self-service profile changes, the counted lines of Who it
affects (D105, G5), D113 to D115. Constraints: no token an agent holds carries `admin` (ADR 0024); `@pre_authorize`
expressions are derived from `x-baton-authorization` scopes and checked by the contract test, so one operation
has one scope list; changes to v1 stay additive where a client could depend on them (ADR 0014). Quality attributes:
deny by default, least privilege for agents, counts equal to what the screen lists (console.md, rule 98). Must not
change: the step-up rule, the journal's content rules (no personal data in payloads), the run's pinned version.

## Decision

1. **The scope list is the scope every allowed caller holds; the role rule picks the path.** When an admin and a
   non-admin role may both make a write, the operation declares the scope both hold, and the handler requires the
   `admin` scope on the admin path only:
   - `addTeamMember`, `removeTeamMember`: scopes `[read]`; an admin with the admin scope (403
     `recent-sign-in-required` without it), or **a lead of that team in the console session only**, never through a
     token an agent holds. The member must be an active person and the team not archived (409
     `transition-not-allowed`). A lead may promote, demote and remove members, themself included.
   - `publishSchemaVersion`, `withdrawSchemaVersion`: scopes `[read]`; organization definitions need the admin scope
     (a step-up, as the Security engineer decided for definitions that affect everyone's new items); a project
     playbook needs a maintainer of the project, in the console session since ADR 0043 (no token an agent holds).
   - `putProjectPolicy`: scopes `[read]`; an admin with the admin scope, or a maintainer of the project in the
     console session with a sign-in under 15 minutes (D119, [ADR 0043](0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md)).
2. **Self-service profile through its own operation.** `PATCH /v1/me` (`updateMe`) is console only, scopes `[read]`,
   with the body `MeUpdate` (`display_name`, `time_zone`, `additionalProperties: false`), `If-Match` on the member's
   version, and the answer `Me`. `updateMember` stays admin only and drops its self clause. Both journal
   `member.profile_changed` with the changed field names, never the values.
3. **`Member.teams` lists `MemberTeam`** (`team` as a `TeamRef`, `role`, `added_at`). No server or client emitted the
   field before (the server's member body leaves it out), so replacing its item schema breaks no reader.
4. **`Me.member` is nullable**: null exactly when `principal.kind` is `service`; a delegated token's member is the
   delegating member. `principal.service_account` (`ServiceAccountRef`) names the service account of a service or
   delegated token.
5. **Registered MCP clients add no protocol mappers.** Allowed Protocol Mapper Types takes an empty list for the
   anonymous and the authenticated subtypes, and the realm leaves `allowedProtocolMapperTypesForClientAdministrators`
   unset; the audience comes only from the `baton-mcp` scope ([mcp-auth.md](../../contracts/mcp-auth.md)).
6. **Reads by definition version with a total.** `listItems` takes `template` (an exact item-type reference) and
   `listRuns` takes `playbook` (an exact playbook reference); `WorkItemPage.total` is present when `template` or
   `type` is given, `RunPage.total` when `playbook` is given. A total counts every match the caller may see, at the
   page's journal position; admins and a project's maintainers, who publish and withdraw, see every record the
   version affects. Indexes `work_items_template_ix`, `work_items_type_ix` and `progress_runs_playbook_ix` serve them
   ([data-model.md](../architecture/data-model.md)).
7. **The discovery documents are operations**: `getProtectedResourceMetadata` and
   `getMcpProtectedResourceMetadata`, public, so the filter's public list names exactly these two paths and no other
   `/.well-known/` path. The Security engineer serves them from a controller.
8. **D113:** `baton source bind|unbind|ls`, `baton corpus add|remove|ls` and `baton agent set` in
   [hooks.md](../../contracts/hooks.md); MCP tools `baton_corpus_add` (`addCorpusEntry`) and `baton_agent_set`
   (`updateAgent` on the calling agent only), both under `baton.work`. `baton_result_record`'s description names
   every result kind it accepts.
9. **D114:** a run pinned to a playbook version keeps running on it after the version is withdrawn: its steps start,
   close and are approved as pinned. Only a new start naming the withdrawn version answers 422 `schema-withdrawn`
   with `fixed_by`; a start without a version takes the latest version that is not withdrawn.
10. **D115: step approval requests.** When every exit criterion of a running step is met except `approvals_given`,
    baton opens one request of kind `approval`, subject `step:<stp_ id>`, to each member who may approve it (the
    role its approvals name on the run's project, or the run's starter for `requester`; never a member on whose
    behalf the results or checks the step approves were produced, nor their producing session, R33.6; the step's own
    assignee may approve it, D127). Its inbox item is kind `approval` with the actions open, approve, and reject.
    `answerRequest`, and in a chat the destructive tool `baton_step_approve` (ADR 0043, which replaced
    `baton_answer` for this), record the same approval as `approveStep` (approve false records a rejected approval
    and needs a reason). Once the step has its approvals, or leaves running, baton withdraws the step's other open
    requests. The MCP App lists them through `baton_inbox` (`kind: approval`), with a link to the console's inbox
    and no Approve button (D117).
11. **Connector claims are carried like any claim.** The `claims` check no longer refuses `carried_by_handoff_id` on a
    `connector` claim, as claims.md P10 and ADR 0040 already carry every non-file claim; while carried, the sending
    session's calls do not renew it, and a return to a connector session grants a `connector` claim.
12. **MCP details from the build:** `cacheScope` is `private` (MCP 2026-07-28 defines only `public` and `private`);
    an unknown or foreign session handle answers `not-found`, so the two stay indistinguishable (C-AI-02); inlined
    output schemas leave out descriptions and examples, which makes `tools/list` about a third smaller.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/step-approval-dark.svg">
  <img src="../architecture/diagrams/step-approval-light.svg" alt="When a running step has everything it needs except its approvals, baton opens an approval request to each member who may approve it. The approver answers in the console inbox, or in a chat through baton_step_approve, which the host confirms, against the step's checks or results; the last approval closes the step and baton withdraws the step's other open requests." width="100%">
</picture>

## Options considered

| Decision | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Team lead writes | A. Scopes `[read]`, the admin scope checked on the admin path, leads in the console only | One operation, admin tokens keep working; the handler holds the role rule, as for every project role | **Chosen** |
| | B. Scopes `[work]` | Readable, but admin tokens carry only `admin` and `read`, so the CLI admin path breaks, and agents of a lead could change teams | Rejected |
| | C. A separate lead operation | Two operations for one write and one journal entry, for no structural gain: the body has the same two roles | Rejected |
| Self-service profile | A. `updateMe`, console only, a body without `org_role` | The organization role cannot be reached through it, whatever the handler does; an agent cannot rename its member | **Chosen** |
| | B. `updateMember` with scopes `[read]` and a handler rule for `org_role` | No new operation, but a handler bug elevates a member to admin, and a member's own agent could change the name others see | Rejected |
| `Member.teams` | A. A new `MemberTeam` item schema | Exact; nothing emitted the old shape | **Chosen** |
| | B. An optional `team` on `TeamMember` | Additive, but `TeamMember.member` stays required and repeats the member | Rejected |
| | C. A new field beside `teams` | Strictly additive, but leaves a wrong field in v1 forever | Rejected |
| Service account `getMe` | A. Nullable `member` plus `principal.service_account` | Says what the caller is; the server already answers null | **Chosen** |
| | B. A separate `getServiceAccountMe` | Every client branches on the token kind before its first call | Rejected |
| Mappers | A. No mapper of any type | The audience has one source; a client cannot add an audience of another realm resource | **Chosen** |
| | B. The audience mapper only, as before | Lets a client point its tokens at another resource of the realm; Keycloak 26.8 already refuses it without the realm attribute, so it only misleads | Rejected |
| Who it affects | A. Version filters on `listItems` and `listRuns` with a total | Counts and names from one read the console already uses; visibility rules apply unchanged | **Chosen** |
| | B. Usage counts on `SchemaVersion` | No names for the withdraw dialog; a count on every version read; counts of records the caller cannot see | Rejected |
| | C. A usage operation per version | One more operation per kind, and the same visibility work as A | Rejected |
| Discovery documents | A. Operations of `openapi.yaml` | The public list and the routes are checked against the contract | **Chosen** |
| | B. Documented in mcp-auth.md only | A public endpoint the contract test cannot see; the filter exempted every `/.well-known/` path | Rejected |
| Step approvals | A. Requests of kind `approval` opened by baton, answered with `answerRequest` and `baton_answer` | Reuses the inbox, the request states, the answer tool and its evidence; one request per approver | **Chosen** |
| | B. A new inbox kind pointing at the step, answered with `approveStep` | A second answer path in every client and a new chat tool input for run and step | Rejected |
| | C. The command to copy only (D115's alternative) | No inbox work, but the approver of the deliverable has no path in the console | Rejected by D115 |

## Threats

Modeled with the Security engineer (2026-12-21); no objection to any item.

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| `addTeamMember`, `removeTeamMember` | Elevation: an injected agent of a lead adds someone to a team and with it to the team's projects | The lead path only in the console session; agent-held tokens never; journaled with the actor |
| `addTeamMember` by an admin | Elevation with a stolen device token | The admin path needs the admin scope (step-up or admin token) |
| `updateMe` | Elevation to admin; spoofing by renaming oneself | The body has no role; console only; the change is journaled by field name |
| `publishSchemaVersion`, `withdrawSchemaVersion` | Tampering with every member's new items through a definition | Organization definitions need the admin scope; project playbooks only their maintainers |
| `getMe` for a service account | Information disclosure by inventing a member | `member` is null; only the service account's id and name |
| Dynamic client registration | Tampering: a client adds an audience mapper for another resource | No mapper type is allowed when a client registers or updates itself |
| `listItems?template=`, `listRuns?playbook=` totals | Information disclosure of records in projects the caller cannot see | Totals count only what the caller may see |
| Discovery documents | Elevation through a broad filter exemption | The public list names the two paths exactly |
| `baton_agent_set` | Tampering: an agent gives another agent capabilities to receive steps | The calling agent only; `baton.work` scope; journaled `agent.capabilities_changed` |
| `baton_corpus_add` | Tampering: spam entries in a corpus | Contributors of the project only, as `addCorpusEntry`; baton fetches nothing |
| Step approval requests, `baton_answer` | Elevation: self-approval through a chat | The producers of what the step approves never receive a request and cannot answer one (R33.6, 409 `self-approval`; the assignee may since D127); a chat approves only through the host-confirmed `baton_step_approve` (ADR 0043) |

## Consequences

- Team leads manage their teams in the console; admins keep the CLI path with an admin token.
- Members change their own name and time zone in the console; the CLI has no profile command.
- The console's counted lines of Who it affects, Withdraw and Hide replace their fallback sentences (G5).
- The contract test's expressions change for the operations whose scopes changed; their controllers follow.
- A step that needs approvals reaches its approvers' inboxes and chats; an approver with many maintainers on a
  project sees requests that other maintainers may answer first, which baton then withdraws.
- Revisited in [ADR 0043](0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md): `putProjectPolicy`'s
  scope (D119) and the explicit `consoleCsrf` security on every mutating operation.
