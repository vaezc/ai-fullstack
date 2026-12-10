import asyncio
import json
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.config import Settings, get_settings
from app.db.redis import get_redis
from app.db.session import async_session_factory
from app.main import app
from app.models import User
from app.routers import chat as chat_router
from app.services.llm import LLMStreamChunk, LLMToolCall, LLMUsage


def _new_user_payload() -> dict[str, str]:
    return {
        "email": f"agent-{uuid.uuid4().hex}@example.com",
        "display_name": "Agent测试",
        "password": "Agent-password-99!",
    }


async def _cleanup_user(email: str) -> None:
    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.email == email.lower()))
        await session.commit()


async def _cleanup_rate_limit_keys(*keys: str) -> None:
    if not keys:
        return
    try:
        client = get_redis()
        await client.delete(*keys)
    except Exception:
        pass


def _parse_sse_events(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


async def test_hitl_interrupt_approve_cross_thread_memory_and_reject_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_a = _new_user_payload()
    user_b = _new_user_payload()
    user_a_id: str | None = None
    user_b_id: str | None = None

    base_settings = get_settings()
    local_settings = Settings(
        app_env=base_settings.app_env,
        database_url=base_settings.database_url,
        redis_url=base_settings.redis_url,
        jwt_secret=base_settings.jwt_secret,
        llm_api_key="",
        embedding_api_base="",
        embedding_api_key="",
        embedding_dim=768,
    )
    monkeypatch.setattr("app.routers.agent.get_settings", lambda: local_settings)
    monkeypatch.setattr("app.routers.chat.get_settings", lambda: local_settings)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            reg_a = await client.post("/users", json=user_a)
            assert reg_a.status_code == 201
            user_a_id = reg_a.json()["user"]["id"]
            login_a = await client.post(
                "/auth/login",
                json={"email": user_a["email"], "password": user_a["password"]},
                headers={"X-Forwarded-For": "198.51.100.61"},
            )
            headers_a = {"Authorization": f"Bearer {login_a.json()['access_token']}"}

            reg_b = await client.post("/users", json=user_b)
            assert reg_b.status_code == 201
            user_b_id = reg_b.json()["user"]["id"]
            login_b = await client.post(
                "/auth/login",
                json={"email": user_b["email"], "password": user_b["password"]},
                headers={"X-Forwarded-For": "198.51.100.62"},
            )
            headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}

            # 1. Conversation 1: trigger HITL interrupt for save_user_memory
            conv1 = await client.post("/conversations", json={}, headers=headers_a)
            conv1_id = conv1.json()["conversation"]["id"]

            interrupt_res = await client.post(
                f"/conversations/{conv1_id}/messages/stream",
                json={"content": "记住：以后回答前端问题请优先给 TypeScript 示例", "rag_enabled": False},
                headers=headers_a,
            )
            assert interrupt_res.status_code == 200
            events = _parse_sse_events(interrupt_res.text)
            event_names = [name for name, _ in events]
            assert event_names == ["meta", "interrupt", "done"]
            interrupt_data = events[1][1]
            run_id = interrupt_data["run_id"]
            assert interrupt_data["status"] == "waiting_approval"
            assert interrupt_data["tool_name"] == "save_user_memory"
            assert events[2][1]["interrupted"] is True

            # Verify durable checkpoint exists in GET /agent/runs
            runs_res = await client.get(
                f"/agent/runs?conversation_id={conv1_id}", headers=headers_a
            )
            assert runs_res.status_code == 200
            assert runs_res.json()["runs"][0]["id"] == run_id
            assert runs_res.json()["runs"][0]["status"] == "waiting_approval"

            # User B cannot resume User A's checkpoint
            forbidden_resume = await client.post(
                f"/agent/runs/{run_id}/resume",
                json={"decision": "approved"},
                headers=headers_b,
            )
            assert forbidden_resume.status_code == 404

            # User A approves and resumes from checkpoint
            approved = await client.post(
                f"/agent/runs/{run_id}/resume",
                json={"decision": "approved"},
                headers=headers_a,
            )
            assert approved.status_code == 200
            approved_data = approved.json()
            assert approved_data["run"]["status"] == "completed"
            assert approved_data["run"]["decision"] == "approved"
            assert approved_data["created_memory"]["content"] == "以后回答前端问题请优先给 TypeScript 示例"
            memory_id = approved_data["created_memory"]["id"]

            # Re-submitting same run returns 409 idempotency conflict
            duplicate_resume = await client.post(
                f"/agent/runs/{run_id}/resume",
                json={"decision": "approved"},
                headers=headers_a,
            )
            assert duplicate_resume.status_code == 409

            # 2. Brand-new Conversation 2 automatically recalls the cross-thread memory
            conv2 = await client.post("/conversations", json={}, headers=headers_a)
            conv2_id = conv2.json()["conversation"]["id"]
            chat2 = await client.post(
                f"/conversations/{conv2_id}/messages/stream",
                json={"content": "给我一个前端 TypeScript 示例", "rag_enabled": False},
                headers=headers_a,
            )
            assert chat2.status_code == 200
            chat2_events = _parse_sse_events(chat2.text)
            recalled = chat2_events[0][1]["memories"]
            assert len(recalled) >= 1
            assert recalled[0]["content"] == "以后回答前端问题请优先给 TypeScript 示例"

            # 3. Rejecting a save_knowledge_note interrupt writes zero documents
            note_interrupt = await client.post(
                f"/conversations/{conv2_id}/messages/stream",
                json={"content": "保存到知识库：这条笔记应该被拒绝不写入", "rag_enabled": False},
                headers=headers_a,
            )
            note_events = _parse_sse_events(note_interrupt.text)
            note_run_id = note_events[1][1]["run_id"]
            assert note_events[1][1]["tool_name"] == "save_knowledge_note"

            rejected = await client.post(
                f"/agent/runs/{note_run_id}/resume",
                json={"decision": "rejected"},
                headers=headers_a,
            )
            assert rejected.status_code == 200
            assert rejected.json()["run"]["status"] == "rejected"
            assert rejected.json().get("created_document") is None

            # The originating interrupt message must reflect the terminal state on reload,
            # instead of reverting to "waiting_approval" and offering buttons again.
            msgs_after_reject = await client.get(
                f"/conversations/{conv2_id}/messages", headers=headers_a
            )
            interrupt_msgs = [
                m
                for m in msgs_after_reject.json()["messages"]
                if (m.get("metadata_json") or {}).get("interrupt", {}).get("run_id")
                == note_run_id
            ]
            assert interrupt_msgs, "interrupt message not found in history"
            assert interrupt_msgs[0]["metadata_json"]["interrupt"]["status"] == "rejected"
            assert interrupt_msgs[0]["metadata_json"]["interrupt"]["decision"] == "rejected"

            docs = await client.get("/documents", headers=headers_a)
            assert docs.json()["documents"] == []

            # 4. Delete memory & verify isolation
            forbidden_del = await client.delete(f"/memories/{memory_id}", headers=headers_b)
            assert forbidden_del.status_code == 404

            deleted_mem = await client.delete(f"/memories/{memory_id}", headers=headers_a)
            assert deleted_mem.status_code == 200
            mems_after = await client.get("/memories", headers=headers_a)
            assert mems_after.json()["memories"] == []
    finally:
        await _cleanup_user(user_a["email"])
        await _cleanup_user(user_b["email"])
        keys = [
            "rate_limit:auth_login:198.51.100.61",
            "rate_limit:auth_login:198.51.100.62",
        ]
        if user_a_id:
            keys.append(f"rate_limit:api_usage:{user_a_id}")
        if user_b_id:
            keys.append(f"rate_limit:api_usage:{user_b_id}")
        await _cleanup_rate_limit_keys(*keys)


@pytest.mark.asyncio
async def test_semantic_function_calling_hitl_interrupt(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify LLM-returned parallel tool_calls persist checkpoint and emit interrupt SSE."""
    user = _new_user_payload()
    user_id: str | None = None

    async def fake_stream_chat_completion(**kwargs):
        assert kwargs.get("tools"), "HITL tools schema must be passed to LLM"
        yield LLMStreamChunk(
            usage=LLMUsage(prompt_tokens=20, completion_tokens=15, total_tokens=35),
            finish_reason="tool_calls",
            model="deepseek-flash",
            tool_calls=[
                LLMToolCall(
                    name="save_user_memory",
                    arguments=json.dumps(
                        {"category": "profile", "content": "用户叫 Vae，平时主要写 TypeScript 和 FastAPI"},
                        ensure_ascii=False,
                    ),
                ),
                LLMToolCall(
                    name="save_user_memory",
                    arguments=json.dumps(
                        {"category": "preference", "content": "回答技术问题先给结论再给理由，尽量简洁"},
                        ensure_ascii=False,
                    ),
                ),
            ],
        )

    monkeypatch.setattr(chat_router, "stream_chat_completion", fake_stream_chat_completion)

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            reg = await client.post("/users", json=user)
            assert reg.status_code == 201
            user_id = reg.json()["user"]["id"]

            login = await client.post(
                "/auth/login",
                json={"email": user["email"], "password": user["password"]},
                headers={"X-Forwarded-For": "198.51.100.63"},
            )
            assert login.status_code == 200
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            conv = await client.post("/conversations", json={}, headers=headers)
            conv_id = conv.json()["conversation"]["id"]

            res = await client.post(
                f"/conversations/{conv_id}/messages/stream",
                json={
                    "content": "对了，我叫 Vae，平时主要写 TypeScript 和 FastAPI，以后回答先给结论再给理由。",
                    "rag_enabled": False,
                },
                headers=headers,
            )
            assert res.status_code == 200
            events = _parse_sse_events(res.text)
            event_names = [name for name, _ in events]
            assert event_names == ["meta", "interrupt", "done"]

            interrupt_data = events[1][1]
            assert interrupt_data["tool_name"] == "save_user_memory"
            assert interrupt_data["status"] == "waiting_approval"
            assert "Vae" in interrupt_data["tool_args"]["content"]
            assert "先给结论" in interrupt_data["tool_args"]["content"]
            assert events[2][1]["interrupted"] is True

            # Approve and verify memory is actually persisted
            approved = await client.post(
                f"/agent/runs/{interrupt_data['run_id']}/resume",
                json={"decision": "approved"},
                headers=headers,
            )
            assert approved.status_code == 200
            assert approved.json()["run"]["status"] == "completed"
            assert "Vae" in approved.json()["created_memory"]["content"]
    finally:
        await _cleanup_user(user["email"])
        keys = ["rate_limit:auth_login:198.51.100.63"]
        if user_id:
            keys.append(f"rate_limit:api_usage:{user_id}")
        await _cleanup_rate_limit_keys(*keys)


@pytest.mark.asyncio
async def test_concurrent_resume_executes_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two concurrent approvals of the same run must persist the memory exactly once."""
    user = _new_user_payload()
    user_id: str | None = None

    base_settings = get_settings()
    local_settings = Settings(
        app_env=base_settings.app_env,
        database_url=base_settings.database_url,
        redis_url=base_settings.redis_url,
        jwt_secret=base_settings.jwt_secret,
        llm_api_key="",
        embedding_api_base="",
        embedding_api_key="",
        embedding_dim=768,
    )
    monkeypatch.setattr("app.routers.agent.get_settings", lambda: local_settings)
    monkeypatch.setattr("app.routers.chat.get_settings", lambda: local_settings)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            reg = await client.post("/users", json=user)
            assert reg.status_code == 201
            user_id = reg.json()["user"]["id"]

            login = await client.post(
                "/auth/login",
                json={"email": user["email"], "password": user["password"]},
                headers={"X-Forwarded-For": "198.51.100.72"},
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            conv = await client.post("/conversations", json={}, headers=headers)
            conv_id = conv.json()["conversation"]["id"]

            interrupt_res = await client.post(
                f"/conversations/{conv_id}/messages/stream",
                json={"content": "记住：并发审批只应写入一次", "rag_enabled": False},
                headers=headers,
            )
            events = _parse_sse_events(interrupt_res.text)
            interrupt_data = events[1][1]
            run_id = interrupt_data["run_id"]
            assert interrupt_data["status"] == "waiting_approval"

            first, second = await asyncio.gather(
                client.post(
                    f"/agent/runs/{run_id}/resume",
                    json={"decision": "approved"},
                    headers=headers,
                ),
                client.post(
                    f"/agent/runs/{run_id}/resume",
                    json={"decision": "approved"},
                    headers=headers,
                ),
            )
            statuses = sorted([first.status_code, second.status_code])
            assert statuses == [200, 409]

            approved = first if first.status_code == 200 else second
            assert approved.json()["run"]["status"] == "completed"
            assert approved.json()["created_memory"]["content"] == "并发审批只应写入一次"

            mems = await client.get("/memories", headers=headers)
            matching = [
                m for m in mems.json()["memories"] if m["content"] == "并发审批只应写入一次"
            ]
            assert len(matching) == 1
    finally:
        await _cleanup_user(user["email"])
        keys = ["rate_limit:auth_login:198.51.100.72"]
        if user_id:
            keys.append(f"rate_limit:api_usage:{user_id}")
        await _cleanup_rate_limit_keys(*keys)
