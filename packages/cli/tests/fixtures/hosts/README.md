# Recorded host payloads

This folder holds the hook payloads that Claude Code and Codex really send, so that the parsers and renderers in
`baton_protocol.hooks` are tested against them on macOS, Windows and Linux (contracts/hooks.md, "Fixtures and
tests"). Git keeps these files byte for byte (`.gitattributes` marks the folder `-text`).

## Layout

| Path | What it holds |
| --- | --- |
| `<host>-<version>/<HostEvent>[.<variant>].json` | One payload as the host sent it (a JSON array for a payload fired twice) |
| `<host>-<version>/<name>.event.json` | What the parser must produce: the canonical event, `{"ignored": reason}` or `{"unparsable": reason, "keys": […]}` |
| `<host>-<version>/<name>.answer.<decision>.json` | The exact stdout the renderer prints for `answers/<decision>.json` |
| `<host>-<version>/context.json` | The parse context: repository root, the hook's environment, the files that exist, and the repository and client fields the CLI adds |
| `answers/<decision>.json` | Server answers (`HookAnswer`) the renderer tests use |

`claude-code-2.1.353` and `codex-cli-0.177.4` come from the agent hosts research spikes; the Windows folders come from
public issue reports and one documentation example (the Windows research). Paths were scrubbed to `/Users/dev/src/demo`
by the research, and every host-generated id (session, prompt, tool use, turn, agent) was replaced by a synthetic id
of the same shape, consistently within each host's folder. No payload holds a person's name, email or secret; scan the
folder with `gitleaks dir packages/cli/tests/fixtures` before you commit a new one.

## Add a host version

1. Capture the payloads with a capture hook in a scratch home and a scratch repository, never your own.
2. Copy them into a new `<host>-<version>/` folder, replace the host ids with synthetic ones, and add `context.json`.
3. Write each `.event.json` and `.answer.<decision>.json` by hand from the contract, then run
   `uv run pytest packages/cli/tests/hook/test_host_fixtures.py`. A version is supported only once its fixtures pass.
