# A client's local state is corrupt

Use this runbook when the baton CLI on a device fails on its own files: the session cache, the buffer, or the
watch index.

## Detection

- `baton doctor` reports a state file it cannot read.
- Hooks fail with an error about a file in the device's data folder: `~/Library/Application Support/firefly-baton`
  on macOS, `%LOCALAPPDATA%\firefly-baton` on Windows, `$XDG_STATE_HOME/firefly-baton` on Linux.

## Impact

- Hooks on that device fail open; the member's work there is not coordinated until the state is fixed.

## Steps

1. Run `baton doctor` and follow what it names.
2. Not built yet: `baton doctor --repair`, which rebuilds the session cache and the watch index. Until it exists,
   move the `sessions` folder out of the data folder (keep the `buffer` folder: it holds events not yet sent); the
   next hook starts a new session cache.
3. Run `baton replay` to send any buffered events.

## Verification

1. `baton doctor` reports every check as passing.
2. The next hook call answers without an error.

## See also

[A client's outage buffer is full](outage-buffer-full.md)
