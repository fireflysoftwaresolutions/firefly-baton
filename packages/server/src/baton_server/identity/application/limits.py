"""The device flow's own limits (C-BE-05): failed user code entries per console session. One pyfly ``RateLimiter``
token bucket per key, at most 50,000 keys per replica (the least recently used go first)."""

from __future__ import annotations

import datetime as dt
import math
from collections import OrderedDict

from pyfly.container import component
from pyfly.kernel import RateLimitException
from pyfly.resilience import RateLimiter as TokenBucket

from baton_server.identity.application.outbound import RateLimiter

CAPACITY = 50_000


@component
class BucketRateLimiter(RateLimiter):
    def __init__(self) -> None:
        self._buckets: OrderedDict[str, tuple[TokenBucket, float]] = OrderedDict()

    async def allow(self, key: str, *, limit: int, per: dt.timedelta) -> int | None:
        rate = limit / per.total_seconds()
        found = self._buckets.get(key)
        if found is None:
            found = (TokenBucket(max_tokens=limit, refill_rate=rate), rate)
            self._buckets[key] = found
            if len(self._buckets) > CAPACITY:
                self._buckets.popitem(last=False)
        else:
            self._buckets.move_to_end(key)
        bucket, bucket_rate = found
        try:
            await bucket.acquire()
        except RateLimitException:
            return max(1, math.ceil((1.0 - bucket.available_tokens) / bucket_rate))
        return None
