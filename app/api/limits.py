"""Fixed windows measured from the first admitted request for each principal and budget."""

import math
import os
from collections import OrderedDict
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

PositiveLimit = Annotated[int, Field(ge=1, le=1_000_000)]


class RateSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    chat: PositiveLimit = 10
    authenticated: PositiveLimit = 60
    anonymous: PositiveLimit = 30
    provision: PositiveLimit = 5
    max_keys: PositiveLimit = 4096


class RateLimiter:
    def __init__(self, settings: RateSettings, *, clock=monotonic):
        self.settings = settings
        self.clock = clock
        self.lock = Lock()
        self.windows = {
            name: OrderedDict() for name in ("chat", "authenticated", "anonymous", "provision")
        }

    def retry_after(self, kind, principal):
        with self.lock:
            now = self.clock()
            windows = self.windows[kind]
            # Equal durations within a bucket keep insertion order in expiry order.
            while windows and next(iter(windows.values()))[0] <= now:
                windows.popitem(last=False)
            if principal in windows:
                expires, count = windows[principal]
                if count >= getattr(self.settings, kind):
                    return math.ceil(expires - now)
            elif len(windows) >= self.settings.max_keys:
                return math.ceil(next(iter(windows.values()))[0] - now)
            else:
                expires, count = now + (3600 if kind == "provision" else 60), 0
            windows[principal] = (expires, count + 1)
            return 0

    def check(self, kind, principal):
        wait = self.retry_after(kind, principal)
        if wait:
            raise HTTPException(
                429, detail={"code": "rate_limited"}, headers={"Retry-After": str(wait)}
            )


def _configured_limiter():
    values = {}
    for name in RateSettings.model_fields:
        value = os.getenv("RATE_LIMIT_" + name.upper())
        if value is not None:
            values[name] = value
    return RateLimiter(RateSettings.model_validate(values))


_limiter = _configured_limiter()


def get_limiter():
    return _limiter


def peer(request: Request):
    # Uvicorn runs with proxy header processing disabled in both supported entry points.
    return request.client.host if request.client else "unknown-peer"
