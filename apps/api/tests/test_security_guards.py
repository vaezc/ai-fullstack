import json
import types
import uuid
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core.config import Settings
from app.core.rate_limit import enforce_llm_quota
from app.main import app
from app.routers.auth import read_auth_config
from app.routers.chat import stream_message
from app.routers.documents import upload_document
from app.routers.tickets import generate_ticket_no
from app.routers.users import create_user
from app.schemas.auth import UserCreate
from app.schemas.chat import ChatStreamRequest
from app.services.agent import build_tool_proposal_from_call, detect_hitl_tool_proposal
from app.services.llm import _stream_openai_compatible


class _FakeRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def eval(self, _script: str, _numkeys: int, key: str, ttl: str):
        self.counts[key] = self.counts.get(key, 0) + 1
        return [self.counts[key], int(ttl)]


def _make_request(path: str = "/conversations/test/messages/stream") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [],
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_auth_config_reflects_invite_code(monkeypatch):
    monkeypatch.setattr(
        "app.routers.auth.get_settings",
        lambda: Settings(register_invite_code="", document_async_upload_enabled=True),
    )
    assert await read_auth_config() == {
        "invite_code_required": False,
        "document_async_upload_enabled": True,
    }

    monkeypatch.setattr(
        "app.routers.auth.get_settings",
        lambda: Settings(register_invite_code="demo-2026", document_async_upload_enabled=False),
    )
    assert await read_auth_config() == {
        "invite_code_required": True,
        "document_async_upload_enabled": False,
    }


@pytest.mark.asyncio
async def test_upload_document_returns_503_when_async_upload_disabled(monkeypatch):
    monkeypatch.setattr(
        "app.routers.documents.get_settings",
        lambda: Settings(document_async_upload_enabled=False),
    )
    fake_file = types.SimpleNamespace(filename="demo.pdf", close=AsyncMock(), read=AsyncMock())
    fake_user = types.SimpleNamespace(id=uuid.uuid4())
    fake_session = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await upload_document(
            fake_file,  # type: ignore[arg-type]
            fake_user,  # type: ignore[arg-type]
            fake_session,
        )
    assert exc.value.status_code == 503
    assert "云端演示版未启用" in exc.value.detail
    fake_file.close.assert_awaited_once()
    fake_file.read.assert_not_called()
    fake_session.add.assert_not_called()


@pytest.mark.asyncio
async def test_create_user_rejects_missing_or_wrong_invite_code(monkeypatch):
    monkeypatch.setattr(
        "app.routers.users.get_settings",
        lambda: Settings(register_invite_code="secret-invite"),
    )
    fake_session = AsyncMock()
    response = types.SimpleNamespace(headers={})

    with pytest.raises(HTTPException) as missing_exc:
        await create_user(
            UserCreate(
                email="guest@example.com",
                display_name="Guest",
                password="Password123!",
            ),
            response,  # type: ignore[arg-type]
            fake_session,
        )
    assert missing_exc.value.status_code == 403
    fake_session.scalar.assert_not_called()

    with pytest.raises(HTTPException) as wrong_exc:
        await create_user(
            UserCreate(
                email="guest@example.com",
                display_name="Guest",
                password="Password123!",
                invite_code="wrong-code",
            ),
            response,  # type: ignore[arg-type]
            fake_session,
        )
    assert wrong_exc.value.status_code == 403
    fake_session.scalar.assert_not_called()


@pytest.mark.asyncio
async def test_enforce_llm_quota_per_minute_daily_user_and_global(monkeypatch):
    fake_redis = _FakeRedis()
    monkeypatch.setattr("app.core.rate_limit.get_redis", lambda: fake_redis)

    # 1. Per-minute limit
    settings_minute = Settings(
        rate_limit_enabled=True,
        rate_limit_llm_requests=2,
        rate_limit_llm_window_seconds=60,
        llm_daily_user_limit=0,
        llm_daily_global_limit=0,
    )
    monkeypatch.setattr("app.core.rate_limit.get_settings", lambda: settings_minute)
    await enforce_llm_quota(_make_request(), "user-1")
    await enforce_llm_quota(_make_request(), "user-1")
    with pytest.raises(HTTPException) as exc:
        await enforce_llm_quota(_make_request(), "user-1")
    assert exc.value.status_code == 429
    assert "过于频繁" in exc.value.detail

    # 2. Per-user daily limit
    fake_redis.counts.clear()
    settings_user_daily = Settings(
        rate_limit_enabled=True,
        rate_limit_llm_requests=0,
        llm_daily_user_limit=1,
        llm_daily_global_limit=0,
    )
    monkeypatch.setattr("app.core.rate_limit.get_settings", lambda: settings_user_daily)
    await enforce_llm_quota(_make_request(), "user-2")
    with pytest.raises(HTTPException) as exc2:
        await enforce_llm_quota(_make_request(), "user-2")
    assert exc2.value.status_code == 429
    assert "每日上限 1 次" in exc2.value.detail

    # 3. Global daily circuit breaker across different users
    fake_redis.counts.clear()
    settings_global = Settings(
        rate_limit_enabled=True,
        rate_limit_llm_requests=0,
        llm_daily_user_limit=10,
        llm_daily_global_limit=2,
    )
    monkeypatch.setattr("app.core.rate_limit.get_settings", lambda: settings_global)
    await enforce_llm_quota(_make_request(), "user-a")
    await enforce_llm_quota(_make_request(), "user-b")
    with pytest.raises(HTTPException) as exc3:
        await enforce_llm_quota(_make_request(), "user-c")
    assert exc3.value.status_code == 429
    assert "总对话额度已用完" in exc3.value.detail


@pytest.mark.asyncio
async def test_stream_message_rejects_overlong_input(monkeypatch):
    monkeypatch.setattr(
        "app.routers.chat.get_settings",
        lambda: Settings(llm_max_input_chars=10),
    )
    fake_user = types.SimpleNamespace(id=uuid.uuid4())
    fake_session = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await stream_message(
            uuid.uuid4(),
            ChatStreamRequest(content="12345678901"),
            _make_request(),
            fake_user,  # type: ignore[arg-type]
            fake_session,
        )
    assert exc.value.status_code == 422
    assert "不能超过 10 个字符" in exc.value.detail
    fake_session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_stream_openai_compatible_sends_max_tokens_when_configured():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        sse = (
            'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":3,"completion_tokens":1,"total_tokens":4}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=sse)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        settings_with_cap = Settings(
            llm_api_base="https://llm.test/v1",
            llm_api_key="sk-test",
            llm_max_output_tokens=512,
        )
        chunks = [
            chunk
            async for chunk in _stream_openai_compatible(
                [{"role": "user", "content": "hi"}],
                "test-model",
                settings_with_cap,
                http_client=client,
            )
        ]
        assert any(c.delta == "hi" for c in chunks)
        assert captured_payloads[-1]["max_tokens"] == 512

        settings_no_cap = Settings(
            llm_api_base="https://llm.test/v1",
            llm_api_key="sk-test",
            llm_max_output_tokens=0,
        )
        _ = [
            chunk
            async for chunk in _stream_openai_compatible(
                [{"role": "user", "content": "hi"}],
                "test-model",
                settings_no_cap,
                http_client=client,
            )
        ]
        assert "max_tokens" not in captured_payloads[-1]


def test_detect_and_build_enterprise_service_ticket_proposal():
    proposal = detect_hitl_tool_proposal(
        "帮我提一个 IT 工单：我的办公电脑无法连接公司 VPN，需要开通远程接入权限"
    )
    assert proposal is not None
    assert proposal.tool_name == "create_service_ticket"
    assert proposal.tool_args["category"] == "it_support"
    assert proposal.tool_args["priority"] == "high"
    assert "VPN" in proposal.tool_args["title"]

    hr_proposal = detect_hitl_tool_proposal("请帮我提交工单：需要开具在职证明用于办理签证")
    assert hr_proposal is not None
    assert hr_proposal.tool_args["category"] == "hr_service"

    from_call = build_tool_proposal_from_call(
        "create_service_ticket",
        json.dumps(
            {
                "category": "admin_request",
                "priority": "normal",
                "title": "申请新工位门禁权限",
                "description": "调岗至 5 楼研发区，需要开通门禁卡权限。",
            },
            ensure_ascii=False,
        ),
    )
    assert from_call is not None
    assert from_call.tool_name == "create_service_ticket"
    assert from_call.tool_args["category"] == "admin_request"

    ticket_no = generate_ticket_no()
    assert ticket_no.startswith("TK-")
    assert len(ticket_no) == 16
