# ADR 0018: Angular workspace with a shared library; console through the BFF; the MCP App as a self-contained build

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); Frontend engineer (Trinity) consulted
- **Applies:** D25 (MCP App board in v1), the product owner's reduced console

## Context

The console is Angular 22 with the Firefly design tokens (`brand/tokens.json`, `tokens.css`), read-mostly in v1,
WCAG 2.2 AA on every screen. The MCP App board renders inside Claude and ChatGPT in a sandboxed iframe with a
declared CSP, reaches the server only through host tool calls, and must stay small. Both show the same claim, session
and handoff states with the same labels and icons.

## Decision

1. **One Angular workspace** in `console/` with three projects: `console` (the application), `live-board` (the MCP
   App), and `baton-ui` (a library of tokens, state chips, the claim and session components, the authored-text
   renderer, i18n strings). Standalone components, signals, the new control flow, `inject()`, OnPush, zoneless.
2. **Console data** through the REST API with the BFF cookie and the CSRF header; live updates through
   `EventSource('/v1/stream')`. The server serves the built console under `/` with a strict CSP.
3. **MCP App build:** `live-board` builds to **one self-contained HTML file** (inlined JavaScript and CSS, fonts as
   data URLs or the host's), budget 250 KB gzipped, no network origins in its CSP. It talks only through the MCP
   Apps bridge (`ui/initialize`, `tools/call` for `baton_board`, `baton_handoff_respond`, `baton_release`,
   `baton_request_handoff`), refreshes every 10 seconds while visible and pauses while hidden (D29), and follows the
   host's light or dark theme (R38.15). CI copies the built file into the server package as the content of
   `ui://baton/board`.
4. Text from people is rendered as text (never `innerHTML`), with the author shown, in both builds.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. One workspace, shared library, single-file MCP App (chosen) | Same components and tokens; one toolchain | **Chosen** |
| B. A light bundle in Preact or Lit for the MCP App | Smaller, but a second framework and duplicated state components | Rejected |
| C. Serve the console route inside the iframe | Reuse, but no cookie, an external origin, and a CSP the hosts refuse | Rejected |

## Consequences

- The Frontend engineer owns both builds; the AI engineer serves the file as a resource.
- A bundle-size check in CI fails over 250 KB gzipped.

> **Amended** (2026-12-22): MCP Apps 2026-01-26 defines no nonce; the host builds the frame's policy with
> `script-src 'self' 'unsafe-inline'` and `font-src 'self'` plus declared domains, so decision 3's inlined script
> needs none, and an inlined `data:` font may be refused. The board stays correct in its fallback font stack, and the
> release check (R38.16) records whether Manrope loads in each host; if no host loads it, the build drops it (about
> 25 KB). Decision 3's tool list grows by `baton_handoff` and `baton_answer`, and the board takes the project's name,
> the console's address, the reader and the hold limits from `BoardSnapshot` instead of the text of `baton_status`
> ([mcp-app.md](../../contracts/mcp-app.md#the-snapshot)).
>
> **Amended** (2026-12-24): the console's styles move toward `style-src 'self'` with a nonce in a report-only trial
> first (D237). Each `index.html` answer gets a fresh nonce in its root element's `ngCspNonce`, so Angular's `<style>`
> elements carry it, and the three static `style` attributes become classes. The enforced policy keeps
> `'unsafe-inline'` for styles; a `Content-Security-Policy-Report-Only` header with the nonce and no inline style
> names `report-uri /v1/csp-reports` (`reportCspViolation`). That endpoint is public, takes at most 8 KiB, is limited
> per client address and per replica, stores and journals nothing, and logs only reduced fields (the directive, the
> blocked origin or `inline`, the console path without query or ids), so a flood or a crafted report cannot fill a
> table or put a token, a query string or a script sample in the logs. Once a release's reports show no violation
> from the console itself, the next release enforces the stricter policy and drops `'unsafe-inline'`. Rejected:
> enforcing at once (one missed style breaks a screen for every user, with no signal first), and `report-to` with
> the Reporting API alone (its reports are batched and delayed, and not every browser the console supports sends
> them), so `report-uri` carries the trial.
