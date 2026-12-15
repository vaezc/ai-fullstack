import uuid
from typing import Any

import pytest
from sqlalchemy import delete, select

from app.core.config import Settings, get_settings
from app.db.session import async_session_factory
from app.models import Conversation, User, UserMemory
from app.services import memory_writer


def _local_settings() -> Settings:
    base = get_settings()
    return Settings(
        app_env=base.app_env,
        database_url=base.database_url,
        redis_url=base.redis_url,
        jwt_secret=base.jwt_secret,
        llm_api_key="test-key",
        embedding_api_base="",
        embedding_api_key="",
        embedding_dim=768,
    )


async def _create_test_user_and_conversation(email: str) -> tuple[uuid.UUID, uuid.UUID]:
    async with async_session_factory() as session:
        user = User(email=email, display_name="记忆测试", hashed_password="not-a-real-login-hash")
        session.add(user)
        await session.flush()
        conv = Conversation(user_id=user.id, title="记忆测试会话", model="gpt-4o-mini")
        session.add(conv)
        await session.commit()
        return user.id, conv.id


async def _cleanup_users(*emails: str) -> None:
    async with async_session_factory() as session:
        for email in emails:
            await session.execute(delete(User).where(User.email == email.lower()))
        await session.commit()


async def _list_user_memories(user_id: uuid.UUID) -> list[UserMemory]:
    async with async_session_factory() as session:
        rows = (
            await session.execute(
                select(UserMemory)
                .where(UserMemory.user_id == user_id)
                .order_by(UserMemory.created_at.asc())
            )
        ).scalars().all()
        return list(rows)


async def test_memory_consolidation_add_update_noop_and_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email_a = f"mem-a-{uuid.uuid4().hex}@example.com"
    email_b = f"mem-b-{uuid.uuid4().hex}@example.com"
    settings = _local_settings()

    try:
        user_a_id, conv_a_id = await _create_test_user_and_conversation(email_a)
        user_b_id, conv_b_id = await _create_test_user_and_conversation(email_b)

        # Seed one memory owned by user B to verify cross-user isolation against hallucinated IDs.
        async with async_session_factory() as session:
            other_mem = UserMemory(
                user_id=user_b_id,
                source_conversation_id=conv_b_id,
                category="fact",
                content="用户 B 的隐私记忆",
                embedding=[0.0] * 768,
                metadata_json={"source": "manual"},
            )
            session.add(other_mem)
            await session.commit()
            other_mem_id = str(other_mem.id)

        # 1) ADD: first time mentioning tech stack -> insert one atomic memory
        async def fake_add_json(**kwargs: Any) -> dict[str, Any]:
            return {
                "facts": [
                    {"category": "fact", "content": "用户主要使用 Vue 进行前端开发"},
                ]
            }

        monkeypatch.setattr(memory_writer, "complete_json", fake_add_json)
        res_add = await memory_writer.consolidate_turn_memories(
            user_id=user_a_id,
            conversation_id=conv_a_id,
            user_prompt="我平时主要用 Vue 写前端",
            assistant_reply="好的，了解你常用 Vue。",
            model="gpt-4o-mini",
            settings=settings,
        )
        assert (res_add.added, res_add.updated, res_add.deleted, res_add.noop) == (1, 0, 0, 0)

        memories = await _list_user_memories(user_a_id)
        assert len(memories) == 1
        mem_id = str(memories[0].id)
        assert memories[0].content == "用户主要使用 Vue 进行前端开发"
        assert memories[0].source_conversation_id == conv_a_id
        assert memories[0].metadata_json is not None
        assert memories[0].metadata_json["source"] == "auto_background"

        # 2) UPDATE: tech stack changed Vue -> React -> update existing row instead of duplicating
        update_responses = iter(
            [
                {"facts": [{"category": "fact", "content": "用户现在主力转向 React 开发"}]},
                {
                    "action": "UPDATE",
                    "memory_id": mem_id,
                    "category": "fact",
                    "content": "用户现在主要使用 React 进行前端开发（此前使用 Vue）",
                    "reason": "更新用户最新技术栈偏好",
                },
            ]
        )

        async def fake_update_json(**kwargs: Any) -> dict[str, Any]:
            return next(update_responses)

        monkeypatch.setattr(memory_writer, "complete_json", fake_update_json)
        res_update = await memory_writer.consolidate_turn_memories(
            user_id=user_a_id,
            conversation_id=conv_a_id,
            user_prompt="最近团队切技术栈了，我现在主力写 React",
            assistant_reply="明白，后续示例我优先用 React。",
            model="gpt-4o-mini",
            settings=settings,
        )
        assert (res_update.added, res_update.updated, res_update.deleted, res_update.noop) == (0, 1, 0, 0)

        memories = await _list_user_memories(user_a_id)
        assert len(memories) == 1
        assert memories[0].content == "用户现在主要使用 React 进行前端开发（此前使用 Vue）"
        assert memories[0].metadata_json is not None
        assert memories[0].metadata_json["previous_content"] == "用户主要使用 Vue 进行前端开发"
        assert memories[0].metadata_json["update_count"] == 1

        # 3) NOOP: repeated equivalent fact -> no DB write
        noop_responses = iter(
            [
                {"facts": [{"category": "fact", "content": "用户平时写 React"}]},
                {
                    "action": "NOOP",
                    "memory_id": None,
                    "category": "fact",
                    "content": None,
                    "reason": "已有记忆已包含该事实",
                },
            ]
        )

        async def fake_noop_json(**kwargs: Any) -> dict[str, Any]:
            return next(noop_responses)

        monkeypatch.setattr(memory_writer, "complete_json", fake_noop_json)
        res_noop = await memory_writer.consolidate_turn_memories(
            user_id=user_a_id,
            conversation_id=conv_a_id,
            user_prompt="对，我还是继续写 React",
            assistant_reply="收到。",
            model="gpt-4o-mini",
            settings=settings,
        )
        assert (res_noop.added, res_noop.updated, res_noop.deleted, res_noop.noop) == (0, 0, 0, 1)
        assert len(await _list_user_memories(user_a_id)) == 1

        # 4) Hallucinated cross-user memory_id in DELETE must be rejected as NOOP
        bad_delete_responses = iter(
            [
                {"facts": [{"category": "fact", "content": "忘记我的前端栈"}]},
                {
                    "action": "DELETE",
                    "memory_id": other_mem_id,
                    "category": "fact",
                    "content": None,
                    "reason": "幻觉越权测试",
                },
            ]
        )

        async def fake_bad_delete_json(**kwargs: Any) -> dict[str, Any]:
            return next(bad_delete_responses)

        monkeypatch.setattr(memory_writer, "complete_json", fake_bad_delete_json)
        res_bad_del = await memory_writer.consolidate_turn_memories(
            user_id=user_a_id,
            conversation_id=conv_a_id,
            user_prompt="忘掉我的前端技术栈吧",
            assistant_reply="好的。",
            model="gpt-4o-mini",
            settings=settings,
        )
        assert (res_bad_del.added, res_bad_del.updated, res_bad_del.deleted, res_bad_del.noop) == (0, 0, 0, 1)
        assert len(await _list_user_memories(user_b_id)) == 1

        # 5) Valid DELETE removes user A's memory cleanly
        delete_responses = iter(
            [
                {"facts": [{"category": "fact", "content": "不再记录前端技术栈"}]},
                {
                    "action": "DELETE",
                    "memory_id": mem_id,
                    "category": "fact",
                    "content": None,
                    "reason": "用户明确要求遗忘",
                },
            ]
        )

        async def fake_delete_json(**kwargs: Any) -> dict[str, Any]:
            return next(delete_responses)

        monkeypatch.setattr(memory_writer, "complete_json", fake_delete_json)
        res_del = await memory_writer.consolidate_turn_memories(
            user_id=user_a_id,
            conversation_id=conv_a_id,
            user_prompt="请忘掉我用 React 这件事",
            assistant_reply="好的，已清除。",
            model="gpt-4o-mini",
            settings=settings,
        )
        assert (res_del.added, res_del.updated, res_del.deleted, res_del.noop) == (0, 0, 1, 0)
        assert await _list_user_memories(user_a_id) == []
    finally:
        await _cleanup_users(email_a, email_b)
