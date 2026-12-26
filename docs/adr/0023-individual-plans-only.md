# ADR 0023: v1 runs on individual Claude and ChatGPT plans only

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer; recorded by the tech lead (Morpheus)
- **Applies:** R40, D39 (the developer's answer), D40
- **Amends:** [ADR 0008](0008-integration-surfaces-and-fail-open.md), [ADR 0009](0009-identity-tokens-and-authentication.md),
  [ADR 0017](0017-sessions-lanes-and-host-sessions.md), [ADR 0019](0019-packaging-for-agent-hosts.md),
  [mcp-auth.md](../../contracts/mcp-auth.md), [packaging.md](../../contracts/packaging.md)

## Context

The team works with individual plans: Claude Free, Pro, Max or Ultra, and ChatGPT Plus or Pro. The developer does
not want to depend on Team, Business, Enterprise, or Edu plans. The vendor help pages, checked on 2026-12-21, say:

- Claude custom connectors with remote MCP work on every individual plan, in claude.ai, Cowork, and Claude Desktop.
  Free allows one custom connector. Each person adds the connector to their own account under Customize >
  Connectors, with OAuth or a fixed bearer token in request headers. Team and Enterprise add administrator controls that
  individual plans do not have ([Anthropic help](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)).
- Claude Tag (Claude in Slack) is a Team and Enterprise feature.
- OpenAI lists custom MCP servers in ChatGPT for Business and Enterprise/Edu on the web. Developer mode is no
  longer required, and some Plus users report custom MCP servers working, but OpenAI does not document it for Plus
  or Pro ([OpenAI help](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt)).
- Codex (CLI, IDE extension, the Codex app in ChatGPT desktop, Codex cloud) reads its MCP configuration and hooks
  locally, so it is not gated by the ChatGPT plan's connector rules. Codex cloud's OIDC runner identity is
  Enterprise only.

## Decision

1. No v1 feature requires a Team, Business, Enterprise, or Edu plan.
2. **Claude:** the remote MCP server is a custom connector each member adds to their own account. It accepts OAuth
   (the pre-registered `baton-claude` client, or dynamic registration) and, as the simpler path on every plan, a
   baton connector token sent as a fixed bearer header. The MCP App board is served to Claude as an interactive
   connector. Claude Tag in Slack leaves v1.
3. **ChatGPT:** the ChatGPT app definition ships on the same MCP server and OAuth, as best effort: it works where the
   member's account allows custom MCP servers. The ChatGPT ecosystem is guaranteed in v1 through Codex everywhere it
   runs. The release check runs on the developer's own ChatGPT Plus or Pro account and records what that plan
   allows.
4. **Not built in v1:** managed settings and managed hooks snippets (Claude Code `allowManagedHooksOnly`, Codex
   `requirements.toml`), organization-wide connector distribution, and the Codex cloud OIDC runner identity. Cloud
   sessions on individual plans use the member's connector token and are advise-only (D30); the git hooks and the
   server's fencing still enforce.

## Options considered

- **A, individual plans only (chosen).** Matches how the team works and pays; every member can use baton without
  an organization plan. Cost: ChatGPT chat is best effort, and administrators cannot push the connector or the hooks.
- **B, require Business or Enterprise for ChatGPT and Team for Claude.** Gives managed distribution and documented
  ChatGPT write actions, but the developer ruled it out.

## Consequences

- Each member installs the Claude Code plugin, the Codex plugin and the connector themselves; the docs give one page
  per surface with the steps for an individual account.
- The board shows, for each member, which surfaces are connected and whether their hooks are active.
- If OpenAI documents custom MCP for Plus or Pro later, the ChatGPT app moves from best effort to supported without
  code changes.

> **Amended by [ADR 0041](0041-runner-identity-leaves-v1.md)** (2026-12-21): no individual plan issues a cloud runner identity, so the runner exchange leaves v1.
