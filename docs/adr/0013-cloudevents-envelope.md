# ADR 0013: CloudEvents 1.0 as the envelope of live events and, later, webhooks

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)

## Context

Events for SSE, MCP and webhooks come from one catalog so all three agree (requirements, API and data). Webhooks
(R19) move to the next release, but their envelope decides the shape of the live stream now. CloudEvents 1.0 is a
CNCF graduated specification with a JSON format, required `id`, `source`, `specversion`, `type`, and optional
`subject`, `time`, `datacontenttype`, `dataschema`.

## Decision

1. Every live event and every future webhook delivery is a **CloudEvents 1.0 structured JSON** event:
   `specversion: "1.0"`, `id` = the journal entry id (`jre_…`) or, for events that are not journal entries
   (`presence.digest`, `stream.reload`), a live event id (`lve_…`); `source` = `/orgs/<org>/projects/<project key>`
   (or `/orgs/<org>` for organization chain events, `/orgs/<org>/initiatives/<slug>`); `type` =
   `io.firefly.baton.<entry type>` (`io.firefly.baton.claim.granted`); `subject` = the entry's subject reference;
   `time` = the entry's server time; `datacontenttype: "application/json"`;
   `dataschema` = `https://baton.firefly.dev/schemas/events/<entry type>/v<version>.json`; extension attributes
   `batonseq` (chain sequence), `batonchain`, `batontrust`, `traceparent` when tracing is on.
2. `data` holds the entry payload plus the resolved attribution (ids and display names allowed to the reader); the
   free text of the entry is included only when the reader may see it, and never in webhooks unless the endpoint
   opts in.
3. Webhooks (next release): HTTPS only, private ranges refused unless an admin allows them, HMAC-SHA256 signature
   in `Baton-Signature: t=<unix>,v1=<hex>` over `<t>.<body>`, retried with exponential backoff for 24 hours through
   pyfly's transactional outbox, deduplicated by `id`.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. CloudEvents structured JSON (chosen) | Standard, tooling everywhere, one shape for SSE and webhooks | **Chosen** |
| B. A custom envelope | Shorter, but every consumer learns a new format | Rejected |
| C. CloudEvents binary mode over HTTP headers | Smaller bodies, but SSE needs a single data field | Rejected for SSE; possible for webhooks |

## Consequences

- The event catalog in [events.md](../../contracts/events.md) is the single list of types for the journal, SSE and
  webhooks; a type is versioned (`v1`, `v2`) when its payload changes incompatibly.
