# A replica crashes

Use this runbook when one server replica stops, restarts in a loop, or is stopped in the middle of requests.

## Detection

- That replica's readiness fails or its port refuses connections: `http://<replica>:9090/actuator/health/readiness`.
- Your orchestrator reports restarts of the container (`docker ps`, `kubectl get pods`).

## Impact

- Requests in flight on that replica fail. A transaction it had open leaves nothing behind.
- Clients retry with the same idempotency key on another replica, and the retry has exactly one effect.
- Live streams on that replica end; their readers reconnect with `Last-Event-ID` to another replica.

## Steps

1. Let the load balancer drain the replica; the others take its traffic.
2. Read the end of its log for the cause: an out-of-memory stop, a configuration error at startup (the message
   names the key), or a database error.
3. Fix the cause and let the orchestrator start the replica again. A configuration error stops the replica at
   startup on purpose: do not restart it in a loop.

## Verification

1. Readiness of the replica answers `200`, and the load balancer sends it requests again.
2. The replica's log shows no new error for 5 minutes.

## See also

[PostgreSQL down or failing over](postgresql-down.md) · [Operations guide](../../operations.md)
