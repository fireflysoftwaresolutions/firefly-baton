"""The server's own metrics (ADR 0037, NFR-14): one list of every ``baton_*`` metric, registered with pyfly's
``MetricsRegistry`` and served on the management port at ``/actuator/prometheus``.

``metrics`` imports only pyfly's observability, the standard library and ``baton_protocol``, so every context can
record against it without an import cycle; bindings that read another context's beans live in modules of their own
(``live``), and ``jobs`` records every scheduled job's runs from a bean post-processor, so no job records itself.
"""
