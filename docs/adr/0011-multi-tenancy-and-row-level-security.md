# ADR 0011: One organization per deployment on a multi-tenant schema with row-level security; project roles

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); Database engineer (Dozer) reviews
- **Applies:** D24 (narrowed D12), OQ-18 answer

## Context

No data may cross organizations; another organization's resource answers 404 (R1.5). v1 is built, sized and
validated for one organization per self-hosted deployment, with a schema ready for several (D24). Project roles
derive from the owning team plus explicit grants; every project has exactly one owning team; a new organization
gets a default team with its creator as lead (OQ-18 answer). An agent never exceeds its member.

## Decision

1. **`org_id uuid NOT NULL` on every tenant table**, first column of every composite primary or unique key and of
   every index that serves a tenant query.
2. **Row-level security on every tenant table**, `ENABLE` and `FORCE`, with one policy per table:
   `USING (org_id = current_setting('baton.org_id', true)::uuid) WITH CHECK (same)`. The application sets
   `SET LOCAL baton.org_id = '<uuid>'` (and `baton.member_id`, `baton.principal_kind`) at the start of every
   transaction from the authenticated principal; an unset setting matches nothing. The application role has no
   `BYPASSRLS`.
3. **System jobs** (sweeper, checkpointer, retention) discover due organizations through one `SECURITY DEFINER`
   function, `baton_due_organizations()`, that returns organization ids only, then run one transaction per
   organization with the setting applied.
4. **Project visibility and roles are enforced in the application**, not in RLS: RLS isolates tenants; project
   rights depend on team membership, grants and visibility, which change often and must answer 404 or 403 with
   problem details. One query helper builds the "projects this principal may see" set, reused by lists, search,
   SSE fan-out and the trace walk.
5. **Project roles (OQ-18 answer):** owning team leads are maintainers, owning team members contributors, explicit
   `project_grants` add contributor or maintainer rights, and everyone else in the organization is a viewer when the
   project's visibility is `organization`. Organization admins hold every right; auditors hold viewer and journal
   rights on every project and nothing more.
6. **v1 bounds:** no organization self-signup, no billing, no per-tenant quotas; the first organization and its
   first admin are created by `baton admin bootstrap` at installation.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Shared schema, `org_id`, RLS (chosen) | One migration path, defense in depth against a missed filter | **Chosen** |
| B. Schema per organization | Strong isolation, but N migrations and cross-schema pools | Rejected |
| C. Database per organization | Strongest, but operations per tenant | Rejected for v1; possible for hosted later |
| D. Application filters without RLS | Simpler, but one missed `WHERE` leaks data | Rejected |
| Project rights in RLS too | Defense in depth, but policies that join teams and grants on every row read, and 403 versus 404 cannot be told apart | Rejected |

## Consequences

- Every repository test runs with RLS on; a test suite proves a query without the setting returns nothing.
- Connection poolers must be in transaction mode with `SET LOCAL` (never `SET`), so a pooled connection never keeps
  another transaction's organization.

> **Amended by [ADR 0048](0048-viewers-and-revoking-a-grant.md)** (2026-12-22): decision 5's roles rank viewer, contributor, maintainer, and a member holds the highest their owning-team role (lead, member or viewer), their grant (viewer, contributor or maintainer) and the project's visibility give; a grant never lowers a role, and a viewer never claims, writes or comments (D200).
