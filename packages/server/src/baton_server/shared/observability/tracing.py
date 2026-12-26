"""Every request is traced, whatever its caller's ``traceparent`` says.

pyfly builds the server's tracer provider without a sampler, so the OpenTelemetry SDK takes the one
``OTEL_TRACES_SAMPLER`` names, and by default one that follows the caller's ``traceparent``: a caller that sends its
sampled flag off (``-00``) would leave no server span of its request. :class:`TraceEveryRequest` is a pyfly
``BeanPostProcessor`` that gives the provider the always-on sampler once it is built, before the first request asks
it for a tracer, wherever the server runs and whatever the environment sets. To keep fewer traces, sample in an
OpenTelemetry Collector (docs/operations/monitor.md). A sampler the environment names is not applied, and the start
says so once.
"""

from __future__ import annotations

import os
from typing import Any, Final

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from pyfly.container import component
from pyfly.logging import get_logger

SETTING: Final = "OTEL_TRACES_SAMPLER"
APPLIED: Final = "always_on"

_log = get_logger(__name__)


@component
class TraceEveryRequest:
    """Gives the server's tracer provider the always-on sampler (see the module docs)."""

    singletons_only = True
    """The tracer provider is a singleton."""

    def before_init(self, bean: Any, bean_name: str) -> Any:
        return bean

    def after_init(self, bean: Any, bean_name: str) -> Any:
        if isinstance(bean, TracerProvider) and bean.sampler is not ALWAYS_ON:
            bean.sampler = ALWAYS_ON
            configured = os.environ.get(SETTING, "").strip()
            if configured and configured.lower() != APPLIED:
                _log.warning(
                    "the server traces every request; the trace sampler the environment names is not applied, "
                    "so sample in an OpenTelemetry Collector instead",
                    setting=SETTING,
                    value=configured,
                )
        return bean
