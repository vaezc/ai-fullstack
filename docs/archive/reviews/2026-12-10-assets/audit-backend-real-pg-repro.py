"""真实 PostgreSQL 并发审批复现。
只操作唯一 audit 用户下本次创建的数据，finally 删除该用户级联清理。
不启动服务，不调用真实 LLM/Embedding，不访问已有用户数据。
运行：apps/api/.venv/bin/python <本脚本路径>
"""
import asyncio
import json
import sys
import uuid
from pathlib import Path

repo = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/vae/person/ai-fullstack")
sys.path.insert(0, str(repo / "apps" / "api"))

from sqlalchemy import delete, func, select
from app.core.config import Settings
from app.db.session import async_session_factory, close_db
from app.models import AgentRun, Conversation, Message, User, UserMemory
from app.schemas.agent import AgentResumeRequest
import app.routers.agent as agent


async def main():
    user_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    run_id = uuid.uuid4()
    label = "audit-concurrency-" + uuid.uuid4().hex
    gate = asyncio.Event()
    arrived = 0
    cfg = Settings(
        _env_file=None,
        llm_api_key="",
        embedding_api_base="",
        embedding_api_key="",
    )
    agent.get_settings = lambda: cfg

    async def deterministic_embeddings(texts, settings):
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            gate.set()
        await asyncio.wait_for(gate.wait(), timeout=10)
        return [[1.0] + [0.0] * 767 for _ in texts], "audit-local"

    agent.embed_texts = deterministic_embeddings
    try:
        async with async_session_factory() as session:
            user = User(
                id=user_id,
                email=label + "@example.com",
                display_name="审查临时用户",
                hashed_password="audit-not-a-login-credential",
            )
            session.add(user)
            await session.flush()
            session.add(Conversation(
                id=conversation_id,
                user_id=user_id,
                title=label,
            ))
            await session.flush()
            session.add(AgentRun(
                id=run_id,
                user_id=user_id,
                conversation_id=conversation_id,
                status="waiting_approval",
                pending_tool_name="save_user_memory",
                pending_tool_args={
                    "content": label,
                    "category": "preference",
                },
            ))
            await session.commit()

        async def approve():
            async with async_session_factory() as session:
                user = await session.get(User, user_id)
                return await agent.resume_agent_run(
                    run_id,
                    AgentResumeRequest(decision="approved"),
                    user,
                    session,
                )

        result = await asyncio.wait_for(
            asyncio.gather(approve(), approve()),
            timeout=20,
        )
        async with async_session_factory() as session:
            count = await session.scalar(
                select(func.count(UserMemory.id)).where(UserMemory.user_id == user_id)
            )
            message_count = await session.scalar(
                select(func.count(Message.id)).where(
                    Message.conversation_id == conversation_id
                )
            )
            run = await session.get(AgentRun, run_id)
            output = {
                "returned_statuses": [item["run"].status for item in result],
                "memory_count": count,
                "assistant_message_count": message_count,
                "persisted_run_status": run.status,
                "verification_boundary": "real PostgreSQL; local deterministic Embedding",
            }
            print("REAL_PG_CONCURRENT_RESUME", json.dumps(output))
        assert count == 2, output
        assert message_count == 2, output
    finally:
        try:
            async with async_session_factory() as session:
                await session.execute(delete(User).where(User.id == user_id))
                await session.commit()
            async with async_session_factory() as session:
                remaining = await session.scalar(
                    select(func.count(User.id)).where(User.id == user_id)
                )
                memories_remaining = await session.scalar(
                    select(func.count(UserMemory.id)).where(UserMemory.user_id == user_id)
                )
                print("CLEANUP", json.dumps({
                    "users_remaining": remaining,
                    "memories_remaining": memories_remaining,
                }))
                assert remaining == 0 and memories_remaining == 0
        finally:
            await close_db()


if __name__ == "__main__":
    asyncio.run(main())

