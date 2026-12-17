"""隔离后端复现：不连接数据库/Redis，不调用真实 LLM/Embedding。
运行示例：
  cd /home/vae/person/ai-fullstack/apps/api
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python /mnt/c/Users/xiaoc/.codex/visualizations/2026/12/09/01a2585c-344e-7dd3-b8aa-e91b682fb814/audit-backend-repro.py

使用生产函数与真实 ORM/Pydantic 模型，仅替换外部依赖。
并发审批使用两个 fake session 的同一 waiting_approval 快照；
这不是对真实 PostgreSQL 并发事务的验证。
"""
import asyncio
import json
import inspect
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

# 默认 WSL 仓库路径，也可由第一个参数覆盖。
repo = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/vae/person/ai-fullstack")
sys.path.insert(0, str(repo / "apps" / "api"))

from fastapi import HTTPException, Request, Response
from app.core.config import Settings
import app.core.rate_limit as rl
import app.routers.chat as chat
import app.routers.agent as agent
from app.models import AgentRun, UserMemory
from app.schemas.agent import AgentResumeRequest
from app.services.llm import LLMStreamChunk


async def main():
    cfg = Settings(
        _env_file=None, llm_api_key="", embedding_api_base="", embedding_api_key=""
    )

    # 一、生产限流依赖 + 内存 Redis 替身。
    rl.get_settings = lambda: cfg
    counts = Counter()

    class FakeRedis:
        async def eval(self, script, nk, key, seconds):
            counts[key] += 1
            return counts[key], 60

    rl.get_redis = lambda: FakeRedis()
    dependency = rl.make_ip_rate_limit("auth_login", lambda: 2, lambda: 60)
    statuses = []
    forwarded_values = (
        ["203.0.113.1, 198.51.100.40"] * 3
        + ["203.0.113.2, 198.51.100.40", "203.0.113.3, 198.51.100.40"]
    )
    for xff in forwarded_values:
        request = Request({
            "type": "http",
            "method": "POST",
            "path": "/auth/login",
            "headers": [(b"x-forwarded-for", xff.encode())],
            "client": ("172.18.0.5", 1234),
        })
        try:
            await dependency(request, Response())
            statuses.append(200)  # 仅表示限流依赖放行，不代表登录成功。
        except HTTPException as exc:
            statuses.append(exc.status_code)

    assert statuses == [200, 200, 429, 200, 200], statuses
    print("IP_RATE_LIMIT", json.dumps({
        "same_actual_client_status": statuses,
        "redis_keys": list(counts),
    }))

    # 二、生产流处理器 + 假模型分片 + 模拟落库失败。
    async def chunks(**kwargs):
        yield LLMStreamChunk(delta="test reply")

    async def fail_persist(**kwargs):
        raise OSError("simulated DB outage")

    chat.stream_chat_completion = chunks
    chat._persist_assistant_result = fail_persist
    request = SimpleNamespace(
        is_disconnected=lambda: asyncio.sleep(0, result=False)
    )
    user_id, conversation_id, message_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    events = []
    stream_options = (
        {"user_prompt": "hi"}
        if "user_prompt" in inspect.signature(chat._stream_and_persist_reply).parameters
        else {}
    )
    async for item in chat._stream_and_persist_reply(
        request=request,
        request_id="audit",
        user_id=user_id,
        conversation_id=conversation_id,
        conversation_title="audit",
        user_message_id=message_id,
        effective_model="mock",
        provider="mock",
        rag_enabled=False,
        prompt_messages=[{"role": "user", "content": "hi"}],
        citations=[],
        memories_payload=[],
        settings=cfg,
        **stream_options,
    ):
        event, data = item.strip().split("\n")
        events.append([event, json.loads(data[6:])])

    assert [event[0] for event in events] == [
        "event: meta", "event: delta", "event: done"
    ], events
    assert events[-1][1]["message_id"] is None
    print("FAILED_PERSIST_STREAM", json.dumps(events))

    # 三、生产 resume 处理器 + 两个隔离快照 + Embedding 屏障。
    agent.get_settings = lambda: cfg
    barrier = asyncio.Event()
    arrived = 0
    now = datetime.now(timezone.utc)
    run_id = uuid.uuid4()
    memory_count = 0

    async def fake_embeddings(texts, settings):
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            barrier.set()
        await barrier.wait()
        return [[0.1] * 768 for _ in texts], "mock"

    agent.embed_texts = fake_embeddings

    class FakeSession:
        def __init__(self):
            self.run = AgentRun(
                id=run_id,
                user_id=user_id,
                conversation_id=conversation_id,
                status="waiting_approval",
                pending_tool_name="save_user_memory",
                pending_tool_args={
                    "content": "audit concurrent approval",
                    "category": "preference",
                },
                created_at=now,
                updated_at=now,
            )
            self.added = []
            self.executions = 0

        async def execute(self, statement):
            self.executions += 1
            if self.executions == 1:
                return SimpleNamespace(scalar_one_or_none=lambda: self.run)

        def add(self, obj):
            nonlocal memory_count
            if isinstance(obj, UserMemory):
                memory_count += 1
            obj.id = uuid.uuid4()
            obj.created_at = now
            obj.updated_at = now
            self.added.append(obj)

        async def flush(self):
            pass

        async def commit(self):
            pass

        async def refresh(self, obj):
            pass

    result = await asyncio.wait_for(
        asyncio.gather(*[
            agent.resume_agent_run(
                run_id,
                AgentResumeRequest(decision="approved"),
                SimpleNamespace(id=user_id),
                FakeSession(),
            )
            for _ in range(2)
        ]),
        timeout=5,
    )
    returned_statuses = [item["run"].status for item in result]
    assert returned_statuses == ["completed", "completed"]
    assert memory_count == 2, memory_count
    print("CONCURRENT_RESUME", json.dumps({
        "returned_statuses": returned_statuses,
        "memory_insertions": memory_count,
        "verification_boundary": "fake sessions; not real PostgreSQL",
    }))


if __name__ == "__main__":
    asyncio.run(main())

