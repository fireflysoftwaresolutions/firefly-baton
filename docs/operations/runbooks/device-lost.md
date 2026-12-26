# A device is lost

Use this runbook when a member's laptop or other device with baton's credentials is lost or stolen.

## Detection

- The member reports it.

## Impact

- The device's keychain holds its device token; whoever unlocks the device could act as the member.
- The device's outage buffer may hold events that were never sent.

## Steps

1. Mark the device lost as an admin, or as the member from another device, with the REST operation `revokeDevice`
   (`POST /v1/devices/{deviceId}:revoke`) and a reason; `listDevices` finds its id.
2. Every token of the device fails within 5 seconds. A later replay from that device is refused and journaled.
3. The member signs in on their new device with `baton login`.

## Verification

1. The device shows as lost in `listDevices`, and its tokens answer `401`.

## See also

[A token is leaked or stolen](token-leaked.md)
