import json
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.config import Settings, get_settings
from app.db.redis import get_redis
from app.db.session import async_session_factory
from app.main import app
from app.models import User
from app.routers import chat as chat_router
from app.services.llm import LLMError, stream_chat_completion


def _new_user_payload() -> dict[str, str]:
    return {
        "email": f"chat-{uuid.uuid4().hex}@example.com",
        "display_name": "对话测试",
        "password": "Day4-password-99!",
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


async def test_conversations_require_authentication() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/conversations")
        assert res.status_code == 401
        assert "request_id" in res.json()


async def test_chat_stream_persists_messages_usage_and_isolates_users(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_a = _new_user_payload()
    user_b = _new_user_payload()
    user_a_id: str | None = None
    user_b_id: str | None = None

    # Ensure deterministic local mock streaming even if host .env sets LLM_API_KEY
    base_settings = get_settings()
    mock_settings = Settings(
        app_env=base_settings.app_env,
        database_url=base_settings.database_url,
        redis_url=base_settings.redis_url,
        jwt_secret=base_settings.jwt_secret,
        llm_api_key="",
        llm_model="gpt-4o-mini",
    )
    monkeypatch.setattr("app.routers.chat.get_settings", lambda: mock_settings)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            reg_a = await client.post("/users", json=user_a)
            assert reg_a.status_code == 201
            user_a_id = reg_a.json()["user"]["id"]
            login_a = await client.post(
                "/auth/login",
                json={"email": user_a["email"], "password": user_a["password"]},
                headers={"X-Forwarded-For": "198.51.100.41"},
            )
            token_a = login_a.json()["access_token"]
            headers_a = {"Authorization": f"Bearer {token_a}"}

            reg_b = await client.post("/users", json=user_b)
            assert reg_b.status_code == 201
            user_b_id = reg_b.json()["user"]["id"]
            login_b = await client.post(
                "/auth/login",
                json={"email": user_b["email"], "password": user_b["password"]},
                headers={"X-Forwarded-For": "198.51.100.42"},
            )
            token_b = login_b.json()["access_token"]
            headers_b = {"Authorization": f"Bearer {token_b}"}

            # 1. Create conversation for User A
            created = await client.post("/conversations", json={}, headers=headers_a)
            assert created.status_code == 201
            conv_id = created.json()["conversation"]["id"]
            assert created.json()["conversation"]["title"] == "新对话"

            # 2. User B cannot access or stream User A's conversation
            forbidden_msgs = await client.get(
                f"/conversations/{conv_id}/messages", headers=headers_b
            )
            assert forbidden_msgs.status_code == 404
            forbidden_stream = await client.post(
                f"/conversations/{conv_id}/messages/stream",
                json={"content": "偷看测试"},
                headers=headers_b,
            )
            assert forbidden_stream.status_code == 404

            # 3. User A streams a message via SSE
            stream_res = await client.post(
                f"/conversations/{conv_id}/messages/stream",
                json={"content": "解释一下 SSE 和 WebSocket 的区别", "rag_enabled": True},
                headers=headers_a,
            )
            assert stream_res.status_code == 200
            assert stream_res.headers["content-type"].startswith("text/event-stream")
            assert stream_res.headers.get("x-accel-buffering") == "no"
            assert stream_res.headers.get("x-request-id")

            events = _parse_sse_events(stream_res.text)
            event_names = [name for name, _ in events]
            assert event_names[0] == "meta"
            assert "delta" in event_names
            assert event_names[-1] == "done"

            meta_payload = events[0][1]
            assert meta_payload["provider"] == "mock"
            assert meta_payload["conversation_id"] == conv_id
            assert meta_payload["conversation_title"].startswith("解释一下 SSE")

            streamed_text = "".join(
                data["content"] for name, data in events if name == "delta"
            )
            assert "本地模拟流" in streamed_text
            assert "解释一下 SSE 和 WebSocket 的区别" in streamed_text

            done_payload = events[-1][1]
            assert done_payload["usage"]["total_tokens"] > 0
            assert done_payload["chunk_count"] > 1
            assert done_payload["message_id"]

            # 4. Persisted messages match user + assistant turns
            msgs_res = await client.get(
                f"/conversations/{conv_id}/messages", headers=headers_a
            )
            assert msgs_res.status_code == 200
            msgs = msgs_res.json()["messages"]
            assert len(msgs) == 2
            assert msgs[0]["role"] == "user"
            assert msgs[0]["content"] == "解释一下 SSE 和 WebSocket 的区别"
            assert msgs[1]["role"] == "assistant"
            assert msgs[1]["content"] == streamed_text
            assert msgs[1]["metadata_json"]["provider"] == "mock"

            # 5. Token usage was automatically recorded in PostgreSQL
            usage_before_delete = await client.get("/usage/summary", headers=headers_a)
            assert usage_before_delete.status_code == 200
            summary = usage_before_delete.json()["summary"]
            assert summary["request_count"] == 1
            assert summary["total_tokens"] == done_payload["usage"]["total_tokens"]

            # 6. Deleting conversation removes messages but preserves TokenUsageLog
            deleted = await client.delete(f"/conversations/{conv_id}", headers=headers_a)
            assert deleted.status_code == 200
            assert deleted.json()["ok"] is True

            listed = await client.get("/conversations", headers=headers_a)
            assert listed.status_code == 200
            assert listed.json()["conversations"] == []

            usage_after_delete = await client.get("/usage/summary", headers=headers_a)
            assert usage_after_delete.status_code == 200
            assert usage_after_delete.json()["summary"]["total_tokens"] == summary["total_tokens"]
    finally:
        await _cleanup_user(user_a["email"])
        await _cleanup_user(user_b["email"])
        keys = [
            "rate_limit:auth_login:198.51.100.41",
            "rate_limit:auth_login:198.51.100.42",
        ]
        if user_a_id:
            keys.append(f"rate_limit:api_usage:{user_a_id}")
        if user_b_id:
            keys.append(f"rate_limit:api_usage:{user_b_id}")
        await _cleanup_rate_limit_keys(*keys)


async def test_stream_reports_persistence_failure_instead_of_fake_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If persisting the assistant reply fails, emit an error event, not a normal done."""
    user = _new_user_payload()
    user_id: str | None = None

    base_settings = get_settings()
    mock_settings = Settings(
        app_env=base_settings.app_env,
        database_url=base_settings.database_url,
        redis_url=base_settings.redis_url,
        jwt_secret=base_settings.jwt_secret,
        llm_api_key="",
        llm_model="gpt-4o-mini",
    )
    monkeypatch.setattr("app.routers.chat.get_settings", lambda: mock_settings)

    async def _boom(**kwargs):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(chat_router, "_persist_assistant_result", _boom)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            reg = await client.post("/users", json=user)
            assert reg.status_code == 201
            user_id = reg.json()["user"]["id"]
            login = await client.post(
                "/auth/login",
                json={"email": user["email"], "password": user["password"]},
                headers={"X-Forwarded-For": "198.51.100.71"},
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            conv = await client.post("/conversations", json={}, headers=headers)
            conv_id = conv.json()["conversation"]["id"]

            stream_res = await client.post(
                f"/conversations/{conv_id}/messages/stream",
                json={"content": "这条回复会落库失败", "rag_enabled": False},
                headers=headers,
            )
            assert stream_res.status_code == 200

            events = _parse_sse_events(stream_res.text)
            event_names = [name for name, _ in events]
            assert "error" in event_names
            assert "done" not in event_names

            error_payload = next(data for name, data in events if name == "error")
            assert error_payload.get("persist_failed") is True
            assert "保存失败" in error_payload["detail"]
    finally:
        await _cleanup_user(user["email"])
        keys = ["rate_limit:auth_login:198.51.100.71"]
        if user_id:
            keys.append(f"rate_limit:api_usage:{user_id}")
        await _cleanup_rate_limit_keys(*keys)


async def test_openai_compatible_stream_client_parses_deltas_and_usage() -> None:
    sse_body = (
        'data: {"id":"chatcmpl-1","model":"gpt-4o-mini","choices":[{"delta":{"content":"你好，"},"finish_reason":null}]}\n\n'
        'data: {"id":"chatcmpl-1","model":"gpt-4o-mini","choices":[{"delta":{"content":"全栈工程师！"},"finish_reason":"stop"}]}\n\n'
        'data: {"id":"chatcmpl-1","model":"gpt-4o-mini","choices":[],"usage":{"prompt_tokens":24,"completion_tokens":8,"total_tokens":32}}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("https://mock-llm.example/v1/chat/completions")
        assert request.headers["authorization"] == "Bearer sk-test-secret-key"
        body = json.loads(request.content.decode("utf-8"))
        assert body["stream"] is True
        assert body["stream_options"] == {"include_usage": True}
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse_body.encode("utf-8"),
        )

    settings = Settings(
        llm_api_base="https://mock-llm.example/v1",
        llm_api_key="sk-test-secret-key",
        llm_model="gpt-4o-mini",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        chunks = [
            chunk
            async for chunk in stream_chat_completion(
                messages=[{"role": "user", "content": "hi"}],
                model="gpt-4o-mini",
                settings=settings,
                http_client=client,
            )
        ]

    deltas = [c.delta for c in chunks if c.delta]
    assert deltas == ["你好，", "全栈工程师！"]
    usages = [c.usage for c in chunks if c.usage is not None]
    assert len(usages) == 1
    assert usages[0].prompt_tokens == 24
    assert usages[0].completion_tokens == 8
    assert usages[0].total_tokens == 32


async def test_openai_compatible_stream_client_surfaces_clean_error_without_leaking_key() -> None:
    secret_key = "sk-super-secret-do-not-leak"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"message": "Invalid API key provided."}},
        )

    settings = Settings(
        llm_api_base="https://mock-llm.example/v1",
        llm_api_key=secret_key,
        llm_model="gpt-4o-mini",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(LLMError) as exc_info:
            async for _ in stream_chat_completion(
                messages=[{"role": "user", "content": "hi"}],
                model="gpt-4o-mini",
                settings=settings,
                http_client=client,
            ):
                pass

    assert "HTTP 401" in str(exc_info.value)
    assert secret_key not in str(exc_info.value)
