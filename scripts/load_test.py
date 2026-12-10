#!/usr/bin/env python3
"""Async HTTP & SSE load test for ai-fullstack API (uses httpx from apps/api/.venv).

Usage:
  apps/api/.venv/bin/python scripts/load_test.py --base-url http://127.0.0.1:8000
  apps/api/.venv/bin/python scripts/load_test.py --base-url http://127.0.0.1:8080/api --requests 60 --concurrency 15
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx


@dataclass
class HealthMetrics:
    total: int
    concurrency: int
    elapsed_s: float
    status_counts: Counter[int]
    latencies_ms: list[float]


@dataclass
class SseRunResult:
    status_code: int
    ttft_ms: float | None
    total_ms: float
    delta_chunks: int
    done: bool
    error: str | None = None


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((p / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def is_local_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


async def run_health_benchmark(
    client: httpx.AsyncClient,
    total_requests: int,
    concurrency: int,
) -> HealthMetrics:
    sem = asyncio.Semaphore(concurrency)
    status_counts: Counter[int] = Counter()
    latencies_ms: list[float] = []

    async def one_request() -> None:
        async with sem:
            t0 = time.perf_counter()
            try:
                resp = await client.get("/health/ready")
                status_counts[resp.status_code] += 1
            except httpx.HTTPError:
                status_counts[0] += 1
            finally:
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    started = time.perf_counter()
    await asyncio.gather(*(one_request() for _ in range(total_requests)))
    elapsed_s = time.perf_counter() - started
    return HealthMetrics(
        total=total_requests,
        concurrency=concurrency,
        elapsed_s=elapsed_s,
        status_counts=status_counts,
        latencies_ms=latencies_ms,
    )


async def create_bench_session(client: httpx.AsyncClient) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:10]
    email = f"loadtest-{suffix}@example.com"
    password = f"LoadTest!{suffix}99"

    reg = await client.post(
        "/users",
        json={
            "email": email,
            "password": password,
            "display_name": f"LoadTest-{suffix[:4]}",
        },
    )
    if reg.status_code not in (200, 201):
        raise RuntimeError(f"Failed to register loadtest user: {reg.status_code} {reg.text}")

    login = await client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    if login.status_code != 200:
        raise RuntimeError(f"Failed to login loadtest user: {login.status_code} {login.text}")
    token = login.json()["access_token"]

    conv = await client.post(
        "/conversations",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Load Test SSE Session"},
    )
    if conv.status_code not in (200, 201):
        raise RuntimeError(f"Failed to create conversation: {conv.status_code} {conv.text}")
    conversation_id = conv.json()["conversation"]["id"]
    return token, conversation_id


async def run_single_sse(
    client: httpx.AsyncClient,
    token: str,
    conversation_id: str,
    prompt: str,
) -> SseRunResult:
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    delta_chunks = 0
    done = False
    current_event = "message"

    try:
        async with client.stream(
            "POST",
            f"/conversations/{conversation_id}/messages/stream",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "text/event-stream",
            },
            json={"content": prompt, "rag_enabled": False},
        ) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", errors="ignore")
                return SseRunResult(
                    status_code=resp.status_code,
                    ttft_ms=None,
                    total_ms=(time.perf_counter() - t0) * 1000.0,
                    delta_chunks=0,
                    done=False,
                    error=body[:160],
                )

            async for line in resp.aiter_lines():
                if not line:
                    current_event = "message"
                    continue
                if line.startswith("event:"):
                    current_event = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    raw = line.split(":", 1)[1].strip()
                    if current_event == "delta":
                        if ttft_ms is None:
                            ttft_ms = (time.perf_counter() - t0) * 1000.0
                        delta_chunks += 1
                    elif current_event == "done":
                        done = True
                    elif current_event == "error":
                        try:
                            detail = json.loads(raw).get("detail", raw)
                        except json.JSONDecodeError:
                            detail = raw
                        return SseRunResult(
                            status_code=resp.status_code,
                            ttft_ms=ttft_ms,
                            total_ms=(time.perf_counter() - t0) * 1000.0,
                            delta_chunks=delta_chunks,
                            done=False,
                            error=str(detail)[:160],
                        )

            return SseRunResult(
                status_code=resp.status_code,
                ttft_ms=ttft_ms,
                total_ms=(time.perf_counter() - t0) * 1000.0,
                delta_chunks=delta_chunks,
                done=done,
            )
    except httpx.HTTPError as exc:
        return SseRunResult(
            status_code=0,
            ttft_ms=ttft_ms,
            total_ms=(time.perf_counter() - t0) * 1000.0,
            delta_chunks=delta_chunks,
            done=False,
            error=str(exc),
        )


async def run_sse_benchmark(
    client: httpx.AsyncClient,
    token: str,
    conversation_id: str,
    total_streams: int,
    concurrency: int,
) -> list[SseRunResult]:
    sem = asyncio.Semaphore(concurrency)

    async def one_stream(idx: int) -> SseRunResult:
        async with sem:
            return await run_single_sse(
                client,
                token,
                conversation_id,
                f"请用一句话回复：压测编号 {idx + 1}",
            )

    return await asyncio.gather(*(one_stream(i) for i in range(total_streams)))


async def verify_rate_limit(
    client: httpx.AsyncClient,
    token: str,
    max_probes: int,
) -> dict[str, int | str | None]:
    headers = {"Authorization": f"Bearer {token}"}
    status_counts: Counter[int] = Counter()
    limit_header: str | None = None
    retry_after: str | None = None
    first_429_at: int | None = None

    for idx in range(1, max_probes + 1):
        resp = await client.get("/usage/summary", headers=headers)
        status_counts[resp.status_code] += 1
        if limit_header is None:
            limit_header = resp.headers.get("X-RateLimit-Limit")
        if resp.status_code == 429:
            first_429_at = idx
            retry_after = resp.headers.get("Retry-After")
            break

    return {
        "probes_sent": sum(status_counts.values()),
        "ok_200": status_counts[200],
        "limited_429": status_counts[429],
        "first_429_at": first_429_at,
        "x_ratelimit_limit": limit_header,
        "retry_after": retry_after,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="Async HTTP & SSE load test for ai-fullstack")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="API base URL")
    parser.add_argument("--requests", type=int, default=50, help="Total /health/ready requests")
    parser.add_argument("--concurrency", type=int, default=10, help="Health benchmark concurrency")
    parser.add_argument("--sse-requests", type=int, default=4, help="Total SSE stream requests")
    parser.add_argument("--sse-concurrency", type=int, default=2, help="SSE concurrency")
    parser.add_argument("--skip-sse", action="store_true", help="Skip SSE streaming benchmark")
    parser.add_argument("--skip-rate-limit", action="store_true", help="Skip Redis 429 verification")
    parser.add_argument("--rate-limit-probes", type=int, default=70, help="Max probes to trigger 429")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    trust_env = not is_local_url(base_url)

    print(f"=== ai-fullstack Load Test ===")
    print(f"Target: {base_url} (trust_env={trust_env})")

    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(60.0, connect=10.0),
        trust_env=trust_env,
    ) as client:
        # 1. Health readiness benchmark
        hm = await run_health_benchmark(client, args.requests, args.concurrency)
        qps = hm.total / hm.elapsed_s if hm.elapsed_s > 0 else 0.0
        print("\n[1/3] GET /health/ready")
        print(f"  Requests: {hm.total} (concurrency={hm.concurrency}) in {hm.elapsed_s:.2f}s -> {qps:.1f} req/s")
        print(f"  Status:   {dict(hm.status_counts)}")
        print(
            f"  Latency:  P50={percentile(hm.latencies_ms, 50):.1f}ms  "
            f"P95={percentile(hm.latencies_ms, 95):.1f}ms  "
            f"P99={percentile(hm.latencies_ms, 99):.1f}ms  "
            f"Mean={statistics.mean(hm.latencies_ms):.1f}ms"
        )

        token: str | None = None
        conversation_id: str | None = None

        if not args.skip_sse or not args.skip_rate_limit:
            token, conversation_id = await create_bench_session(client)

        # 2. SSE streaming benchmark
        if not args.skip_sse and token and conversation_id:
            sse_results = await run_sse_benchmark(
                client,
                token,
                conversation_id,
                args.sse_requests,
                args.sse_concurrency,
            )
            ttfts = [r.ttft_ms for r in sse_results if r.ttft_ms is not None]
            totals = [r.total_ms for r in sse_results]
            done_count = sum(1 for r in sse_results if r.done)
            print("\n[2/3] POST /conversations/{id}/messages/stream (SSE)")
            print(f"  Streams:  {len(sse_results)} (concurrency={args.sse_concurrency}), done={done_count}/{len(sse_results)}")
            if ttfts:
                print(
                    f"  TTFT:     P50={percentile(ttfts, 50):.1f}ms  "
                    f"P95={percentile(ttfts, 95):.1f}ms  "
                    f"Max={max(ttfts):.1f}ms"
                )
            if totals:
                print(
                    f"  Total:    P50={percentile(totals, 50):.1f}ms  "
                    f"P95={percentile(totals, 95):.1f}ms  "
                    f"Chunks={[r.delta_chunks for r in sse_results]}"
                )
            errors = [r.error for r in sse_results if r.error]
            if errors:
                print(f"  Errors:   {errors}")

        # 3. Redis rate-limit verification
        if not args.skip_rate_limit and token:
            rl = await verify_rate_limit(client, token, args.rate_limit_probes)
            print("\n[3/3] Redis Rate-Limit Probe (GET /usage/summary)")
            print(
                f"  Probes={rl['probes_sent']}  200={rl['ok_200']}  429={rl['limited_429']}  "
                f"X-RateLimit-Limit={rl['x_ratelimit_limit']}  Retry-After={rl['retry_after']}"
            )


if __name__ == "__main__":
    asyncio.run(main())
