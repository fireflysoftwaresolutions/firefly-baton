# Limits and budgets

This page lists the limits baton enforces and the response times it is built to keep, for when you plan a large
team, write a client, or wonder why a request was refused.

`GET /v1/meta` answers the main limits without a token, so a client can read them:

```bash
curl -s https://baton.example.org/v1/meta
```

Its `limits` member holds `patterns_per_claim` (100), `paths_per_check` (10000), `waiters_per_resource` (50), and
`page_max` (500).

## Claims

| Limit | Value | When exceeded |
| --- | --- | --- |
| Patterns per claim | 100 | `too-many-patterns` |
| Paths per check | 10,000 | `too-many-paths`; the `baton` command batches for you |
| Requests waiting for one part | 50 | `queue-full` |
| Pattern length, segments, segment length | 4,096 characters, 128 segments, 255 characters | `invalid-pattern` |
| A named resource | 1 to 200 characters | `validation` |
| A break's reason | 10 to 500 characters | `validation` |
| Waiting in line | 1 minute to 8 hours, 30 minutes by default | `validation` |
| A claim after its session's last sign of life | 2 to 60 minutes, 10 by default | `validation` on the policy |
| The longest hold | 15 minutes to 72 hours, 8 hours by default | `validation` on the policy |
| A work item's lock | 1 to 72 hours, 8 by default | `validation` on the policy |
| A chat session's claim on a document or dataset | 10 to 240 minutes, 60 by default | `validation` on the policy |
| A document part's selector | 600 characters; a heading path of 12 levels of 200 characters | `invalid-pattern` |
| A dataset partition | 10 key and value pairs; keys of 100, values of 200 characters | `validation` |

## Requests and text

| Limit | Value |
| --- | --- |
| A page of a list | 50 by default, 500 at most (`limit`) |
| A reason for a change of scope | 10 to 500 characters, as each operation states |
| A finding's statement; a citation's quoted passage | 2,000 characters; 500 characters |
| A conflict answer's text | 600 characters |
| A session's briefing | 2,000 characters as text |
| An MCP tool's text answer | Within each tool's budget, 6,000 characters at most |
| An MCP request body | 64 KiB by default (`baton.mcp.max-request-body`) |
| An idempotent replay | 24 hours |
| The outage buffer of a device | 7 days, 10,000 events, or 20 MB, whichever comes first |
| One outage replay call | 500 events across 50 sessions; 10,000 events per device per day |
| One state verification | 20 seconds; the same one again after a minute |

## Sign-in

The limits of an organization's own identity provider, its domains, and its links:

| Limit | Value | When exceeded |
| --- | --- | --- |
| Providers of one organization | 1 that is not removed | `transition-not-allowed` |
| A reason for a sign-in change | 10 to 500 characters | `reason-required` |
| A fresh sign-in before a sign-in change | Within the last 15 minutes | `recent-sign-in-required` |
| A client secret | 8 to 512 characters | `validation` |
| Test sign-ins | 10 per organization per hour | `rate-limited` |
| Reading a provider's discovery document or key set | Once per provider per minute | `rate-limited` |
| A test sign-in waiting for the admin | 10 minutes, then it ends | The test shows **Ran out** |
| Turning a provider on | Within 24 hours of a passing test of its live settings | `transition-not-allowed` |
| Group mappings of one provider | 200 | `validation` |
| Claimed domains of one organization | 50 | `transition-not-allowed` |
| Looking a domain up | Once per domain per minute | `rate-limited` |
| A verified domain without its record | Told the first day; lapses after 7 days | The domain stops routing and joining |
| An identity link | 7 days, once | The link shows **Ran out** |
| Break-glass admins | 1 or 2, while the organization requires its provider | `validation` |
| A break-glass session | 1 hour | Sign in again |
| The suspension window | 1 to 30 days, 7 by default; the notice 2 days before | `provider-required` on the member's tokens |
| A client secret's end date | Every admin told 30 days before and on the day | Sign-in through the provider fails after it |
| `sign_in.refused` entries | 60 per organization per hour; the rest counted in one entry per hour | Counted, not refused |

## Response times

baton is built and tested nightly to keep these, measured on the server at a large organization's scale:

| Path | Target |
| --- | --- |
| Checking one path against live claims | p50 under 50 ms, p99 under 200 ms |
| Checking 1,000 and 10,000 paths | p95 under 1 s and under 3 s |
| Claim, renew, release | p95 under 100 ms |
| A hook's round trip | p95 under 300 ms on a local network; past 1.5 s, the fail rule applies |
| A briefing | p95 under 150 ms |
| A change reaching the console or a hook | p95 under 1 s, p99 under 3 s; the next in line granted within 1 s |
| A read as of a past moment | p95 under 100 ms for one record, 500 ms for a first page, over one year of history |
| A trace walk's first page | p95 under 2 s over one year |
| Search | p95 under 1 s |
| A 30-day project report | under 5 s |
| An MCP tool's answer | p95 under 400 ms |
| The console, on a 2020 laptop | LCP under 2.5 s, INP under 200 ms, CLS under 0.1 |
| Restore | Recovery point of 5 minutes, recovery time of 1 hour |

The design's [performance budgets](../architecture/overview.md#performance-budgets) give the load each target is
measured under.

## See also

[Problem types](problem-types.md) · [Configuration](configuration.md) · [Claims](../concepts/claims.md) ·
[ADR 0038: performance budgets](../adr/0038-performance-budgets-and-caches.md)
