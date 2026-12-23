# The identity provider is down

Use this runbook when Keycloak, or the identity provider behind it, does not answer.

## Detection

- Console sign-ins fail at the provider's page, and new device logins do not complete.
- Check the realm directly: `curl -s https://id.example.org/realms/baton/.well-known/openid-configuration`.
- The alert `BatonBreakerOpen` fires when `baton_breaker_open` is 1 for a minute; its `dependency` label is
  `identity-provider`, `keycloak-admin` or `mcp-authorization-server`. Until the outbound calls go through their
  circuit breakers the metric has no series, and each call waits for its 5-second timeout instead of failing at
  once.

## Impact

- Tokens already issued keep working: baton validates its own tokens without the provider.
- New console sign-ins and new connector sign-ins wait until the provider is back.

## Steps

1. Check Keycloak's own health on its management port: `curl -s http://<keycloak>:9000/health/ready`.
2. Restart Keycloak, or follow your provider's status page when it is a hosted one.
3. Nothing to do on baton: it reaches the provider again on the next sign-in.

## Verification

1. A console sign-in completes.
2. `baton login` on a test device completes.

## See also

[The Keycloak realm](../../../deploy/keycloak/README.md)
