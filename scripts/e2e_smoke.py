#!/usr/bin/env python3
"""Cold-start end-to-end acceptance script for ai-fullstack (via Nginx or direct API).

Verifies the complete 7-day product flow on a running stack:
  1. Frontend `/` (optional when --check-web) & API `/health/ready`
  2. Register -> Login (HttpOnly cookie + Bearer JWT) -> /auth/me
  3. Knowledge Base ingestion -> pgvector semantic search
  4. Conversation -> SSE RAG streaming -> message persistence
  5. Persistent Agent HITL interrupt -> resume(approved) -> cross-thread memory recall
  6. Token usage accounting preserved after conversation deletion (ON DELETE SET NULL)
  7. Cross-user isolation (User B gets 404 on User A's conversation & document)

Usage:
  apps/api/.venv/bin/python scripts/e2e_smoke.py --base-url http://127.0.0.1:8080
  apps/api/.venv/bin/python scripts/e2e_smoke.py --api-url http://127.0.0.1:8000 --skip-web
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from urllib.parse import urlparse

import httpx


def is_local_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


async def collect_sse(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    payload: dict[str, object],
) -> tuple[int, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    current_event = "message"
    async with client.stream(
        "POST",
        url,
        headers={**headers, "Accept": "text/event-stream"},
        json=payload,
    ) as resp:
        if resp.status_code != 200:
            body = (await resp.aread()).decode("utf-8", errors="ignore")
            return resp.status_code, [("http_error", {"body": body[:200]})]
        async for line in resp.aiter_lines():
            if not line:
                current_event = "message"
                continue
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                raw = line.split(":", 1)[1].strip()
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    data = {"raw": raw}
                events.append((current_event, data))
        return resp.status_code, events


async def run_e2e(base_url: str, api_prefix: str, check_web: bool, expect_env: str | None) -> None:
    trust_env = not is_local_url(base_url)
    api_base = f"{base_url.rstrip('/')}{api_prefix.rstrip('/')}"
    print("=== ai-fullstack Day 7 Cold-Start E2E Acceptance ===")
    print(f"Web URL: {base_url} | API URL: {api_base} (trust_env={trust_env})")

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(60.0, connect=10.0),
        trust_env=trust_env,
    ) as client:
        # 1. Web & API health
        if check_web:
            web_res = await client.get(f"{base_url.rstrip('/')}/")
            assert web_res.status_code == 200, f"Web / returned {web_res.status_code}"
            assert "text/html" in web_res.headers.get("content-type", "")
            print("[PASS 1/7] Frontend GET / -> 200 text/html")
        else:
            print("[SKIP 1/7] Frontend check skipped")

        ready = await client.get(f"{api_base}/health/ready")
        assert ready.status_code == 200, f"/health/ready returned {ready.status_code}: {ready.text}"
        ready_json = ready.json()
        assert ready_json["checks"]["postgres"] == "ok"
        assert ready_json["checks"]["redis"] == "ok"
        if expect_env:
            assert ready_json["env"] == expect_env, f"Expected env={expect_env}, got {ready_json['env']}"
        print(f"[PASS 1/7] API /health/ready -> 200 (env={ready_json['env']}, postgres=ok, redis=ok)")

        # 2. Register + Login + /auth/me (User A & User B)
        tag = uuid.uuid4().hex[:8]
        user_a = {"email": f"e2e-a-{tag}@example.com", "password": f"E2ePassA!{tag}", "display_name": "E2E User A"}
        user_b = {"email": f"e2e-b-{tag}@example.com", "password": f"E2ePassB!{tag}", "display_name": "E2E User B"}

        reg_a = await client.post(f"{api_base}/users", json=user_a)
        assert reg_a.status_code == 201, f"Register A failed: {reg_a.status_code} {reg_a.text}"
        login_a = await client.post(f"{api_base}/auth/login", json={"email": user_a["email"], "password": user_a["password"]})
        assert login_a.status_code == 200, f"Login A failed: {login_a.status_code} {login_a.text}"
        assert "httponly" in login_a.headers.get("set-cookie", "").lower()
        token_a = login_a.json()["access_token"]
        headers_a = {"Authorization": f"Bearer {token_a}"}

        me_a = await client.get(f"{api_base}/auth/me", headers=headers_a)
        assert me_a.status_code == 200 and me_a.json()["user"]["email"] == user_a["email"]

        reg_b = await client.post(f"{api_base}/users", json=user_b)
        assert reg_b.status_code == 201
        login_b = await client.post(f"{api_base}/auth/login", json={"email": user_b["email"], "password": user_b["password"]})
        assert login_b.status_code == 200
        headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}
        print("[PASS 2/7] Auth Register -> Login (HttpOnly Cookie + Bearer JWT) -> /auth/me")

        # 3. Knowledge base ingestion + pgvector search
        doc_res = await client.post(
            f"{api_base}/documents",
            headers=headers_a,
            json={
                "filename": "deploy-guide.md",
                "content": (
                    "ai-fullstack 使用 Nginx 反向代理 FastAPI，并在 /api/ 路由关闭 proxy_buffering 和 gzip，"
                    "保证 SSE 流式对话的首字延迟（TTFT）在毫秒级返回。"
                ),
                "content_type": "text/markdown",
            },
        )
        assert doc_res.status_code == 201, f"Ingest doc failed: {doc_res.status_code} {doc_res.text}"
        doc_id = doc_res.json()["document"]["id"]
        assert doc_res.json()["document"]["chunk_count"] >= 1

        search_res = await client.post(
            f"{api_base}/documents/search",
            headers=headers_a,
            json={"query": "Nginx SSE proxy_buffering 首字延迟", "top_k": 3},
        )
        assert search_res.status_code == 200
        results = search_res.json()["results"]
        assert any(r["document_id"] == doc_id for r in results), f"Doc {doc_id} not recalled: {results}"
        print(f"[PASS 3/7] Knowledge Base ingest -> pgvector search recalled doc ({len(results)} chunks)")

        # 4. Conversation + RAG SSE streaming + persistence
        conv1_res = await client.post(f"{api_base}/conversations", headers=headers_a, json={"title": "Day7 RAG E2E"})
        assert conv1_res.status_code == 201
        conv1_id = conv1_res.json()["conversation"]["id"]

        status, events = await collect_sse(
            client,
            f"{api_base}/conversations/{conv1_id}/messages/stream",
            headers_a,
            {"content": "Nginx 如何保证 SSE 首字延迟？", "rag_enabled": True},
        )
        assert status == 200, f"SSE stream failed: {status} {events}"
        meta_events = [d for ev, d in events if ev == "meta"]
        delta_events = [d for ev, d in events if ev == "delta"]
        done_events = [d for ev, d in events if ev == "done"]
        assert meta_events and meta_events[0].get("citations"), f"Missing RAG citations in meta: {meta_events}"
        assert len(delta_events) > 0 and len(done_events) == 1

        msgs_res = await client.get(f"{api_base}/conversations/{conv1_id}/messages", headers=headers_a)
        assert msgs_res.status_code == 200 and len(msgs_res.json()["messages"]) == 2
        print(f"[PASS 4/7] SSE RAG stream ({len(delta_events)} deltas, citations={len(meta_events[0]['citations'])}) & DB persistence")

        # 5. Persistent Agent HITL interrupt -> resume(approved) -> cross-thread memory recall
        status_int, int_events = await collect_sse(
            client,
            f"{api_base}/conversations/{conv1_id}/messages/stream",
            headers_a,
            {"content": "记住：我偏好深色模式和简洁中文回复", "rag_enabled": False},
        )
        assert status_int == 200
        interrupts = [d for ev, d in int_events if ev == "interrupt"]
        assert interrupts, f"Expected HITL interrupt event, got: {int_events}"
        run_id = interrupts[0]["run_id"]

        resume_res = await client.post(
            f"{api_base}/agent/runs/{run_id}/resume",
            headers=headers_a,
            json={"decision": "approved"},
        )
        assert resume_res.status_code == 200, f"Resume failed: {resume_res.status_code} {resume_res.text}"
        assert resume_res.json()["run"]["status"] == "completed"

        mem_list = await client.get(f"{api_base}/memories", headers=headers_a)
        assert mem_list.status_code == 200 and len(mem_list.json()["memories"]) >= 1

        conv2_res = await client.post(f"{api_base}/conversations", headers=headers_a, json={"title": "Day7 Cross-Thread"})
        assert conv2_res.status_code == 201
        conv2_id = conv2_res.json()["conversation"]["id"]
        status_c2, c2_events = await collect_sse(
            client,
            f"{api_base}/conversations/{conv2_id}/messages/stream",
            headers_a,
            {"content": "请按我偏好的深色模式与中文回复风格总结一下", "rag_enabled": False},
        )
        assert status_c2 == 200
        c2_meta = [d for ev, d in c2_events if ev == "meta"]
        assert c2_meta and c2_meta[0].get("memories"), f"Expected cross-thread memory recall: {c2_meta}"
        print(f"[PASS 5/7] Persistent Agent HITL interrupt -> resume(approved) -> cross-thread recall ({len(c2_meta[0]['memories'])} memories)")

        # 6. Cross-user isolation (User B cannot access User A's resources)
        b_conv = await client.get(f"{api_base}/conversations/{conv1_id}/messages", headers=headers_b)
        assert b_conv.status_code == 404, f"Expected 404 for User B reading User A conv, got {b_conv.status_code}"
        b_doc = await client.delete(f"{api_base}/documents/{doc_id}", headers=headers_b)
        assert b_doc.status_code == 404, f"Expected 404 for User B deleting User A doc, got {b_doc.status_code}"
        print("[PASS 6/7] Cross-user isolation verified (User B -> 404 on User A conversation & document)")

        # 7. Usage accounting preserved after conversation deletion
        usage_before = await client.get(f"{api_base}/usage/summary", headers=headers_a)
        assert usage_before.status_code == 200
        tokens_before = usage_before.json()["summary"]["total_tokens"]
        assert tokens_before > 0

        del_conv = await client.delete(f"{api_base}/conversations/{conv1_id}", headers=headers_a)
        assert del_conv.status_code == 200

        usage_after = await client.get(f"{api_base}/usage/summary", headers=headers_a)
        assert usage_after.status_code == 200
        assert usage_after.json()["summary"]["total_tokens"] == tokens_before
        print(f"[PASS 7/7] Token usage preserved after conversation delete (total_tokens={tokens_before})")
        print("\nALL 7/7 E2E ACCEPTANCE CHECKS PASSED!")


def main() -> None:
    parser = argparse.ArgumentParser(description="Day 7 cold-start E2E acceptance test")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080", help="Nginx / Web root URL")
    parser.add_argument("--api-prefix", default="/api", help="API path prefix (default /api behind Nginx)")
    parser.add_argument("--skip-web", action="store_true", help="Skip frontend GET / check")
    parser.add_argument("--expect-env", default=None, help="Assert /health/ready env value (e.g. production)")
    args = parser.parse_args()

    try:
        asyncio.run(run_e2e(args.base_url, args.api_prefix, not args.skip_web, args.expect_env))
    except AssertionError as exc:
        print(f"\n[FAIL] E2E assertion failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
