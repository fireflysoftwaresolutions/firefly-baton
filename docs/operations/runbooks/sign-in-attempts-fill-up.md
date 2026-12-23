# Sign-in starts fill the login attempts

Use this runbook when sign-in starts use up, or come close to using up, the login attempts the deployment holds.

Every `GET /auth/login` (a console sign-in) and every `GET /auth/broker/authorize` without a session (a connector
such as Claude or ChatGPT) writes a login attempt. An attempt ends when the person comes back from the identity
provider to `/auth/callback`, or 10 minutes after it started. A connector's sign-in also passes through `/auth/login`,
so it holds two attempts until it ends. The deployment holds at most 1,000 attempts at once
(`console_login_attempts_cap`); past that, every new sign-in fails.

Each client address may start 20 sign-ins at once, then one every 30 seconds, on each replica. Past that, it gets
`429 rate-limited` with `Retry-After`, and no attempt is written.

## Detection

- The alert `BatonSignInAttemptsNearCap` fires when `baton_sign_in_attempts_held` stays over 800 (80% of the cap)
  for 5 minutes. Each replica counts the deployment's attempts every 30 seconds. The gauge is `NaN` while its count
  fails, and `BatonScheduledJobStale` names `SignInAttemptsGauge.count` when the count keeps failing.
- The alert `BatonSignInStartsRateLimited` fires when `baton_sign_in_starts_rate_limited_total` grows by more than
  30 a minute across the replicas for 5 minutes. A client that waits for `Retry-After` gets at most about 2 a minute,
  so 30 a minute means a client that ignores it, 15 or more addresses past their allowance, or everyone sharing one
  bucket. Its `route` label is `/auth/login` or `/auth/broker/authorize`; no label names an address, a person, or an
  organization.
- People report that sign-in fails with `429 rate-limited`, or that the console and the connectors cannot sign in
  while signed-in sessions keep working.
- To read both metrics by hand, ask a replica's management port:

  ```bash
  curl -s http://127.0.0.1:9090/actuator/prometheus | grep '^baton_sign_in'
  ```

## Impact

- At 1,000 held attempts, every new console and connector sign-in fails, for every organization of the deployment,
  until attempts end. Each one ends at its callback or 10 minutes after it started.
- Signed-in console sessions, device tokens, and connector tokens keep working. Device sign-ins (`baton login`) have
  their own limit and are not affected.
- An address past its allowance waits up to 30 seconds for each sign-in start. When baton does not trust the proxy
  in front of it, everyone shares the proxy's single bucket: 20 sign-in starts, then two a minute, for the whole
  deployment.

## Steps

1. **Rule out a slow identity provider.** When the provider is slow or down, people start sign-ins that never come
   back, and each retry holds one more attempt for 10 minutes. If `BatonBreakerOpen` fires for `identity-provider`,
   follow [The identity provider is down](identity-provider-down.md). The attempts end on their own once the
   provider answers again.
2. **Find the addresses.** The server's `http_request` log lines carry the method, path, and status but no client
   address; your proxy's access log has it. Count recent sign-in starts by client address, for example in an nginx
   log in the combined format:

   ```bash
   tail -n 100000 /var/log/nginx/access.log \
     | awk '$7 ~ /^\/auth\/(login|broker\/authorize)/ {print $1, $9}' | sort | uniq -c | sort -rn | head -20
   ```

   Each line is a count, an address, and a status: `302` started a sign-in, `429` was refused.
3. **Tell a flood from a busy morning.**

   | Sign | A busy morning | A flood |
   | --- | --- | --- |
   | Starts and callbacks | Most `GET /auth/login` lines are followed within a minute or two by a `GET /auth/callback` | Many starts and few or no callbacks: each attempt stays held for its 10 minutes |
   | Addresses | Many addresses with one to three starts each, from the networks your people work from | A few addresses, or one network, with tens of starts each |
   | Refusals | A few a minute from office addresses while people retry | Tens a minute from the same addresses, which ignore `Retry-After` |
   | When | Starts with the working day and falls within half an hour | Any time, and it holds until it is blocked |
   | Held attempts | Stays well below the cap: 100 sign-ins a minute that each take 30 seconds hold about 50 attempts | Climbs toward 1,000 and stays there |

   A flood from many addresses can fill the cap without a single refusal: 25 addresses for each replica, each
   within its 40 starts in 10 minutes, are enough. A high `baton_sign_in_attempts_held` with few refusals is still
   a flood when the starts have no callbacks.
4. **When one address takes nearly every refusal and it is your proxy's, trust the proxy.** baton then reads every
   person as the proxy's address, so all of them share one bucket. Set `PYFLY_BATON_TRUSTED_PROXIES` to the
   addresses the load balancer or reverse proxy connects from, comma-separated (see
   [Deploy baton](../deploy.md#4-configure-and-start-the-replicas)). Change it in your deployment's configuration in
   git, then roll the replicas.
5. **When it is a flood, block it at the proxy.** baton's limit counts per replica and per address; a limit at the
   proxy counts across the whole deployment. Deny the flooding addresses or networks, or limit both sign-in starts
   per address at the proxy, or at a firewall in front of it. Leave `/auth/callback` open, so people who are already at
   the provider can come back. For example, in nginx, with the same allowance as baton's but for every replica
   together:

   ```nginx
   # In the http block.
   limit_req_zone $binary_remote_addr zone=baton_sign_in:10m rate=2r/m;
   limit_req_status 429;

   # In the server block of baton's public address; baton_replicas is your upstream of the replicas.
   location ~ ^/auth/(login|broker/authorize)$ {
       limit_req zone=baton_sign_in burst=20 nodelay;
       proxy_pass http://baton_replicas;
   }
   ```

6. **Leave the cap and the attempts alone during the incident.** Deleting attempts by hand fails the sign-ins of
   people who are at the provider right now, and a flood fills the free room again within minutes. Once the flood
   is blocked, the attempts end within 10 minutes, and the hourly cleanup removes them. The cap is the database
   trigger `console_login_attempts_cap`: change it only with a new migration through a reviewed pull request, and
   only when real sign-ins outgrow it, that is, when the gauge passes 800 on ordinary mornings and most starts have
   their callback.

## Verification

1. `baton_sign_in_attempts_held` falls below 800 and keeps falling; within 10 minutes of the flood's end it is back
   to its usual level.
2. `sum(rate(baton_sign_in_starts_rate_limited_total[5m])) * 60` is back to a few a minute, or none.
3. A console sign-in completes, and a connector, such as Claude or ChatGPT, signs in.

## See also

[Monitor a deployment](../monitor.md) · [The identity provider is down](identity-provider-down.md) ·
[Configuration](../../reference/configuration.md)
