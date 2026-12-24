# The Prometheus image whose promtool checks the alert rules here (tools/tests/test_alert_rules_promtool.py). It is
# never built: a Dockerfile is where Dependabot finds the pinned image and proposes a newer one.
FROM quay.io/prometheus/prometheus:v3.17.0@sha256:6f3b8b7ead4fb2d146b89503b5d244ee51dfa58316badee0fabbbca78c141438
# The upstream image already runs as nobody; said here too, so a scan of this file sees no root user.
USER nobody
