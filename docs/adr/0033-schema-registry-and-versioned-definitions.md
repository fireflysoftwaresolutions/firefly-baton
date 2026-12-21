# ADR 0033: The schema registry, versioned definitions, and work item types as data

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v8, R48; design v7, R41) and the tech lead (Morpheus), D82, D84; designed by
  the Software architect (The Architect); Backend engineer (Tank), Senior engineer (Neo), Database engineer (Dozer)
  and Frontend engineer (Trinity) informed
- **Applies:** R41, R48, D82, OQ-52; research note recommendation 11
- **Amends:** [ADR 0014](0014-api-versioning-concurrency-idempotency.md) (writes name a schema version),
  [ADR 0020](0020-identifiers.md) (item id prefixes)

## Context

Every definition in baton must be a versioned, validated contract (R48.1): work item types and their templates,
playbooks, result, evidence and check kinds, handoff packages, briefings, journal payloads, live events and
webhooks, MCP tool inputs and outputs, hook events and the REST API. Organization-defined types and playbooks live in
a registry, immutable once published (R48.3). Work item types become organization data (R41.1), and the built-in
ones need id prefixes that do not collide (OQ-52: document, data, decision and deliverable all start with D, and
`R` reads like a requirement anchor).

Forces:

- **Requirements:** a write names its schema version and is validated against exactly that version, else 422 with
  the JSON pointer of each error (R48.2); a wrong published version is withdrawn by a fixed one and records written
  under it stay valid (D82); a contract test checks every operation, tool, hook event, live event and journal
  payload against its published schema (R48.5); an item keeps its template version until an explicit move (R41.5).
- **Constraints:** JSON Schema 2020-12 and OpenAPI 3.1 (the same dialect); `jsonschema` 4.26.0 is already locked in
  the workspace; pyfly's `plugins` and `rule_engine` are not adopted (organization kinds are data, not code).
- **Quality attributes:** validating a write must fit the write's latency budget; the registry must answer on every
  replica the same (R50.3).

## Decision

1. **One registry of documents, by reference.** A registry reference is `<namespace>:<kind>/<name>@<version>`, for
   example `baton:item-type/research@1` or `org:playbook/vendor-due-diligence@3`. Namespace `baton` holds the
   built-in documents shipped with the release; namespace `org` holds the organization's and its projects' documents
   (a project document records its project). Names are 1 to 63 lowercase letters, digits and hyphens; versions are
   integers from 1, assigned at publication.
2. **Two families of kinds.** _Definitions_, which an organization may publish: `item-type`, `playbook`,
   `result-kind`, `check-kind`, `evidence-kind` and `capability`; each is validated against its meta-schema
   (`baton:meta/<kind>@1`, shipped under `contracts/schemas/meta/`). _Payload schemas_, which only baton publishes:
   `handoff-package`, `briefing`, `journal-payload`, `live-event`, `webhook`, `mcp-tool`, `hook-event`; the server
   builds them at start from `openapi.yaml`, `mcp-tools.json` and the events catalog, with the contract's version,
   so the registry and the contracts can never differ.
3. **Built-in definitions are files.** `contracts/schemas/` holds the meta-schemas, the eleven item types, fourteen
   result kinds, five check kinds and five evidence kinds; `contracts/playbooks/` holds the six built-in playbooks
   ([ADR 0034](0034-playbooks-and-procedures.md)). `tools/check_contract_documents.py` validates each against its
   meta-schema and checks every reference between them in CI. At start the server loads them into the registry as
   namespace `baton`; a release that changes one ships it as a new version.
4. **Immutable, withdrawn only by a fix (D82).** A published version never changes and is never deleted; its
   canonical digest (SHA-256 of the RFC 8785 form) is stored. `withdraw` needs the fixed version's reference: new
   writes naming the withdrawn version answer 422 `schema-withdrawn` with the fix named; records written under it stay
   valid and readable under it.
5. **Writes name the exact version.** Item creation names its type's template (`template: "baton:item-type/research@1"`,
   or the type key, which resolves to the current version and is echoed back); results name `kind_ref`, checks
   `kind_ref`, playbook runs the playbook reference. A REST body is validated by the API version (`/v1`). Unknown,
   withdrawn or mismatched references answer 422 `schema-version-unknown`, `schema-withdrawn` or `validation` with
   `errors[].pointer` (RFC 6901) for every error.
6. **Safe schemas.** At publication: at most 64 KiB, nesting depth 32, 1,000 subschemas; `$ref` only to `#…` or to
   registry references, resolved from the registry and never fetched; `pattern` and `patternProperties` keys at most
   200 characters, refused when they contain a backreference or a quantified group that itself contains a quantifier;
   `format` annotates only. Validating one write is capped at 100 ms of CPU, then 422 `schema-too-expensive`.
   Compiled validators are cached per reference on each replica; a version never changes, so the cache needs no
   invalidation.
7. **Work item types as data.** A type has a key (`^[a-z][a-z0-9-]{0,39}$`), a name, an id prefix of 1 to 3
   capital letters unique in the organization, and a template (a registry document of kind `item-type`) with its
   typed fields (text, number, date, choice, member, URI; at most 25 per type), description sections, done-when
   criteria, required checks (by check kind), required approvals (count and project role), expected result kinds and
   its procedure. Built-in types and prefixes (OQ-52):

   | Type | Prefix | Type | Prefix | Type | Prefix |
   | --- | --- | --- | --- | --- | --- |
   | task | `T` | research | `RS` | review | `RV` |
   | feature | `F` | analysis | `AN` | decision | `DEC` |
   | bug | `B` | document | `DOC` | deliverable | `DLV` |
   | spike | `S` | data | `DAT` | | |

   Reserved, never a type prefix: `P` and `L` (plans and lessons), `D`, `E` and `M` (devkit's decisions,
   escalations and messages), `R`, `AC`, `EC`, `UC`, `OQ`, `NFR` and `PO` (requirement anchors in plans). Item ids
   become `^[A-Z]{1,3}-[0-9a-z]{11,13}$`; devkit's four types keep their ids (R41.7). An admin may rename or hide a
   built-in type, never change its prefix.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. One registry by reference, definitions as JSON Schema 2020-12 documents with meta-schemas, payload schemas generated from the contracts (chosen) | One validator and one dialect; payload schemas cannot drift from the contracts | **Chosen** |
| B. Free-form JSON fields per type without schemas | Simple, but reports, filters and validation across teams break (the research note's GitHub and Jira evidence) | Rejected |
| C. Organization kinds as server plugins (pyfly `plugins`) | Arbitrary logic, but code loaded into the server and non-deterministic behavior | Rejected |
| D. Hand-maintained copies of the payload schemas in the registry | Visible files, but two sources of truth for every payload | Rejected |
| E. Semantic versions for registry documents | Expresses compatibility, but compatibility of a JSON Schema is undecidable in general; integers with immutability are exact | Rejected |
| F. One-letter prefixes for the new types | Short, but D, R and P collide with decisions, requirement anchors and plans | Rejected (OQ-52) |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `publishSchemaVersion` | Denial of service by an expensive schema; SSRF through a remote `$ref` | The limits of decision 6; `$ref` never fetched |
| `publishSchemaVersion` | Elevation: a template or playbook removes a required check or approval | A playbook step can add requirements, never remove the template's; independence is not configurable ([ADR 0034](0034-playbooks-and-procedures.md)) |
| Registry reads | Information disclosure of a project's playbooks | Project documents are readable by members who may see the project; organization and built-in documents by every authenticated client (R48.3) |
| Withdrawal | Tampering: rewriting history by withdrawing | Withdrawal changes no record, needs the fix, is journaled and admin-only |

## Consequences

- `work_items.type` becomes the type key with a foreign key to `item_types`; `work_items.template_ref` and
  `fields` are added; the human id check widens to three capital letters (data-model.md).
- New operations under `/v1/schemas` and `/v1/item-types` (openapi.yaml); `getSchemaDocument` serves the exact
  document as `application/schema+json`.
- The console shows each item's template version and offers "move to the current template" with a reason (R41.5).
- A release that changes a built-in document ships a new version; the old one stays readable for the records that
  name it.

> **Amended by [ADR 0015](0015-devkit-importer-and-backend-contract.md#ids-of-11-characters)** (2026-12-21): item
> ids allow 11 to 13 characters after the prefix, because most real devkit ids have 11.
