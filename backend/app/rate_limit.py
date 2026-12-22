import math
import time
import uuid
from datetime import datetime, timezone

from fastapi import Depends, HTTPException
from redis.exceptions import RedisError

from .auth import Principal, get_principal
from .db import redis_client as r

_LUA = """
local k, now, w, lim = KEYS[1], tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', k, 0, now - w)
if redis.call('ZCARD', k) >= lim then
  local o = redis.call('ZRANGE', k, 0, 0, 'WITHSCORES')
  return {0, tonumber(o[2]) + w - now}
end
redis.call('ZADD', k, now, ARGV[4])
redis.call('PEXPIRE', k, w)
return {1, 0}
"""
_sliding = r.register_script(_LUA)


def rate_limit(scope: str, user: int, guest: int, window: int = 60, daily_guest: int | None = None):
    """Dependency: authenticate, then enforce sliding-window (+ optional guest daily) quota."""

    def dep(p: Principal = Depends(get_principal)) -> Principal:
        now = int(time.time() * 1000)
        try:
            ok, wait = _sliding(
                keys=[f"rl:{scope}:{p.uid}"],
                args=[now, window * 1000, guest if p.guest else user, uuid.uuid4().hex],
            )
            if not ok:
                raise HTTPException(429, "rate_limited", headers={"Retry-After": str(max(1, math.ceil(wait / 1000)))})
            if p.guest and daily_guest:
                k = f"rl:d:{scope}:{p.uid}:{datetime.now(timezone.utc):%Y%m%d}"
                n = r.incr(k)
                if n == 1 or r.ttl(k) < 0:
                    r.expire(k, 86400)
                if n > daily_guest:
                    raise HTTPException(429, "daily_quota", headers={"Retry-After": str(max(1, r.ttl(k)))})
        except RedisError:
            raise HTTPException(503, "limiter_unavailable", headers={"Retry-After": "5"}) from None
        return p

    return dep
