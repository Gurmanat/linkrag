#!/usr/bin/env python3
"""Cached vs uncached redirect latency.

Uncached run deletes the Redis key `l:<code>` before every request, so it needs --redis-url
and concurrency <= number of codes (enforced) to keep each in-flight request a true miss.
"""
import argparse
import asyncio
import time

import httpx


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


async def run(client, base, codes, n, conc, before=None):
    lat, bad, sem = [], 0, asyncio.Semaphore(conc)

    async def one(i):
        nonlocal bad
        code = codes[i % len(codes)]
        async with sem:
            if before:
                await before(code)
            t = time.perf_counter()
            try:
                r = await client.get(f"{base}/{code}", follow_redirects=False)
                ok = r.status_code == 307
            except httpx.HTTPError:
                ok = False
            dt = (time.perf_counter() - t) * 1000
        if ok:
            lat.append(dt)
        else:
            bad += 1

    t0 = time.perf_counter()
    await asyncio.gather(*(one(i) for i in range(n)))
    return lat, bad, time.perf_counter() - t0


def report(name, lat, bad, wall):
    if not lat:
        print(f"{name:9s} no successful responses ({bad} errors)")
        return
    print(f"{name:9s} n={len(lat)} err={bad} p50={pct(lat, .5):.1f}ms p95={pct(lat, .95):.1f}ms rps={len(lat) / wall:.0f}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--codes", required=True, help="comma-separated existing short codes")
    ap.add_argument("--redis-url", help="enables uncached run (deletes l:<code> before each request)")
    ap.add_argument("-n", type=int, default=500)
    ap.add_argument("-c", type=int, default=20)
    a = ap.parse_args()
    codes = [c for c in a.codes.split(",") if c]
    base = a.base.rstrip("/")
    limits = httpx.Limits(max_connections=a.c * 2)
    async with httpx.AsyncClient(limits=limits, timeout=10) as client:
        for c in codes:  # warm cache + connections
            await client.get(f"{base}/{c}", follow_redirects=False)
        report("cached", *await run(client, base, codes, a.n, a.c))
        if not a.redis_url:
            print("uncached  skipped (pass --redis-url)")
            return
        from redis.asyncio import Redis

        rds = Redis.from_url(a.redis_url)
        report("uncached", *await run(client, base, codes, a.n, min(a.c, len(codes)),
                                      before=lambda code: rds.delete(f"l:{code}")))
        await rds.aclose()


if __name__ == "__main__":
    asyncio.run(main())
