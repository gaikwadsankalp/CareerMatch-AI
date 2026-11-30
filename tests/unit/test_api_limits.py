from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from app.api.limits import RateLimiter, RateSettings


def test_windows_capacity_and_concurrency():
    now = [10.0]
    limiter = RateLimiter(RateSettings(chat=3, max_keys=2), clock=lambda: now[0])
    with ThreadPoolExecutor(max_workers=12) as pool:
        waits = list(pool.map(lambda _: limiter.retry_after("chat", "a"), range(20)))
    assert waits.count(0) == 3 and waits.count(60) == 17
    assert limiter.retry_after("chat", "b") == 0
    assert limiter.retry_after("chat", "c") == 60
    now[0] += 59.5
    assert limiter.retry_after("chat", "a") == 1
    now[0] += 0.5
    assert limiter.retry_after("chat", "c") == limiter.retry_after("chat", "a") == 0
    with pytest.raises(ValidationError):
        RateSettings(provision=0)
