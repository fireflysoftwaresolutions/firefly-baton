# baton is unreachable from clients

Use this runbook when devices cannot reach baton: the server is down, or the network between them is.

## Detection

- Hooks show the fail-open warning; `baton status` on a device shows an outage and a buffer that grows.
- `baton doctor` names the check that fails (server, network, certificate).

## Impact

- Work goes on uncoordinated: hooks fail open by default, so edits are not blocked, and claims are not checked.
- Projects that set fail closed deny edits of paths that need a claim while baton is unreachable.
- Events wait in the device's outage buffer and replay in order when baton is back.

## Steps

1. Nothing to do on the device: it probes baton every 30 seconds and replays by itself once it answers.
2. If the server is down, follow [PostgreSQL down or failing over](postgresql-down.md) or
   [A replica crashes](replica-crash.md).
3. If only some devices fail, check their network path, proxy and certificate with `baton doctor`.

## Verification

1. `baton status` shows no outage and an empty buffer.
2. Run `baton replay` once to send what is still buffered; it reports what it sent.

## See also

[A client's outage buffer is full](outage-buffer-full.md)
