import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import async_session_factory
from app.models import UserMemory
from app.services.agent import RetrievedMemory, search_user_memories
from app.services.llm import LLMError, complete_json
from app.services.rag import RAGError, embed_texts

logger = logging.getLogger(__name__)

MemoryCategory = Literal["preference", "fact", "project", "instruction"]
MemoryAction = Literal["ADD", "UPDATE", "DELETE", "NOOP"]

# Keep strong references to fire-and-forget background tasks so GC cannot collect them mid-flight.
_background_tasks: set[asyncio.Task[Any]] = set()

_EXTRACT_SYSTEM_PROMPT = """你是一个严谨的长期记忆抽取器。
请从用户本轮对话中抽取 0~3 条跨会话长期有效的「原子事实」（每条只表达一个独立事实，禁止用分号拼接多件事）。

允许的 category 仅限：
- preference: 回答风格、语言、格式或个人喜好
- fact: 用户的身份、职业、技能栈、所在地等稳定个人事实
- project: 用户正在做的长期项目背景与技术选型
- instruction: 用户希望助手长期遵守的固定协作规则

以下内容必须忽略（返回空数组）：
- 普通知识问答、一次性报错排查、临时任务
- 含糊或带强时效性的闲聊（如“今天天气真好”）
- 助手自己编造的内容（只以用户明确表达的信息为准）

严格输出 JSON 对象：
{"facts": [{"category": "preference|fact|project|instruction", "content": "不超过120字的简洁中文事实"}]}"""

_RECONCILE_SYSTEM_PROMPT = """你是一个长期记忆对账裁决器，负责避免记忆重复与新旧冲突。
给定一条「新抽取的候选事实」和「用户已有最相似的长期记忆列表」，请决定唯一操作：
- ADD: 已有记忆中完全没有覆盖这条新事实，且新事实是正向、有长期价值的事实/偏好时，选择新增。
- UPDATE: 新事实是对某条已有记忆的补充、细化或同类替代（例如技术栈从 Vue 改为 React、咖啡细化为冰美式），必须指定该条已有记忆的 memory_id 并给出合并后的最新 content。
- DELETE: 用户明确否定、撤销、戒除或声明某条已有记忆已失效（例如旧记忆是“喜欢喝咖啡”，新事实是“已经戒掉咖啡/不再喝咖啡”），必须选择 DELETE 并指定该条已有记忆的 memory_id，不要用 UPDATE 保留负向记忆。
- NOOP: 已有记忆已经等价包含该事实；或候选事实是单纯的否定/撤销（如“不再养猫了”）但已有记忆里根本不存在对应的旧记录时，选择 NOOP，不要新增无意义的负向记忆。

严格输出 JSON 对象：
{"action": "ADD|UPDATE|DELETE|NOOP", "memory_id": "仅UPDATE/DELETE时填已有记忆ID否则null", "category": "preference|fact|project|instruction", "content": "ADD/UPDATE时的最终记忆内容", "reason": "简短中文原因"}"""


class ExtractedFact(BaseModel):
    category: MemoryCategory = "preference"
    content: str = Field(min_length=2, max_length=200)


class ExtractedFactList(BaseModel):
    facts: list[ExtractedFact] = Field(default_factory=list, max_length=3)


class MemoryDecision(BaseModel):
    action: MemoryAction = "NOOP"
    memory_id: str | None = None
    category: MemoryCategory = "preference"
    content: str | None = Field(default=None, max_length=200)
    reason: str = ""


@dataclass(slots=True)
class MemoryConsolidationResult:
    added: int = 0
    updated: int = 0
    deleted: int = 0
    noop: int = 0


async def extract_candidate_facts(
    *,
    user_prompt: str,
    assistant_reply: str,
    model: str,
    settings: Settings,
) -> list[ExtractedFact]:
    """Step 1: Ask an LLM to extract 0..3 atomic long-term facts from a single turn."""
    trimmed_prompt = user_prompt.strip()
    if len(trimmed_prompt) < 4:
        return []

    messages = [
        {"role": "system", "content": _EXTRACT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"用户消息：\n{trimmed_prompt[:1500]}\n\n"
                f"助手回复（仅作上下文参考）：\n{assistant_reply.strip()[:800]}"
            ),
        },
    ]
    raw = await complete_json(messages=messages, model=model, settings=settings, temperature=0.0)
    if not raw:
        return []

    try:
        parsed = ExtractedFactList.model_validate(raw)
    except ValidationError:
        return []

    seen: set[str] = set()
    unique_facts: list[ExtractedFact] = []
    for fact in parsed.facts:
        normalized = fact.content.strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            unique_facts.append(ExtractedFact(category=fact.category, content=normalized))
    return unique_facts


async def reconcile_fact_with_existing(
    *,
    fact: ExtractedFact,
    existing: list[RetrievedMemory],
    model: str,
    settings: Settings,
) -> MemoryDecision:
    """Step 2: Compare one candidate fact against top-K existing memories -> ADD/UPDATE/DELETE/NOOP."""
    if not existing:
        return MemoryDecision(
            action="ADD",
            category=fact.category,
            content=fact.content,
            reason="用户暂无相似记忆，直接新增。",
        )

    existing_payload = [
        {
            "memory_id": str(item.id),
            "category": item.category,
            "content": item.content,
            "similarity": item.score,
        }
        for item in existing
    ]
    messages = [
        {"role": "system", "content": _RECONCILE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "candidate_fact": {"category": fact.category, "content": fact.content},
                    "existing_memories": existing_payload,
                },
                ensure_ascii=False,
            ),
        },
    ]
    raw = await complete_json(messages=messages, model=model, settings=settings, temperature=0.0)
    if not raw:
        return MemoryDecision(action="NOOP", reason="裁决返回为空。")

    try:
        decision = MemoryDecision.model_validate(raw)
    except ValidationError:
        return MemoryDecision(action="NOOP", reason="裁决结构非法。")

    valid_ids = {str(item.id) for item in existing}
    if decision.action in {"UPDATE", "DELETE"}:
        if not decision.memory_id or decision.memory_id not in valid_ids:
            return MemoryDecision(action="NOOP", reason="裁决引用的 memory_id 不在候选列表中。")

    if decision.action in {"ADD", "UPDATE"}:
        final_content = (decision.content or fact.content).strip()
        if not final_content:
            return MemoryDecision(action="NOOP", reason="记忆内容为空。")
        decision.content = final_content[:200]

    return decision


async def _apply_memory_decision(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    decision: MemoryDecision,
    settings: Settings,
    result: MemoryConsolidationResult,
) -> None:
    """Persist one validated ADD / UPDATE / DELETE / NOOP decision scoped strictly to user_id."""
    if decision.action == "NOOP":
        result.noop += 1
        return

    if decision.action == "DELETE" and decision.memory_id:
        target_uuid = uuid.UUID(decision.memory_id)
        stmt = select(UserMemory).where(UserMemory.id == target_uuid, UserMemory.user_id == user_id)
        target = (await session.execute(stmt)).scalar_one_or_none()
        if target is None:
            result.noop += 1
            return
        await session.delete(target)
        result.deleted += 1
        return

    content = (decision.content or "").strip()
    if not content:
        result.noop += 1
        return

    vectors, embedding_provider = await embed_texts([content], settings)
    vector = vectors[0]

    if decision.action == "UPDATE" and decision.memory_id:
        target_uuid = uuid.UUID(decision.memory_id)
        stmt = select(UserMemory).where(UserMemory.id == target_uuid, UserMemory.user_id == user_id)
        target = (await session.execute(stmt)).scalar_one_or_none()
        if target is None:
            result.noop += 1
            return
        prev_meta = dict(target.metadata_json or {})
        old_content = target.content
        update_count = int(prev_meta.get("update_count") or 0) + 1
        target.category = decision.category
        target.content = content
        target.embedding = vector
        target.source_conversation_id = conversation_id
        target.metadata_json = {
            **prev_meta,
            "source": "auto_background",
            "embedding_provider": embedding_provider,
            "previous_content": old_content,
            "last_reason": decision.reason[:200],
            "update_count": update_count,
        }
        result.updated += 1
        return

    memory = UserMemory(
        user_id=user_id,
        source_conversation_id=conversation_id,
        category=decision.category,
        content=content,
        embedding=vector,
        metadata_json={
            "source": "auto_background",
            "embedding_provider": embedding_provider,
            "reason": decision.reason[:200],
        },
    )
    session.add(memory)
    result.added += 1


async def consolidate_turn_memories(
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_prompt: str,
    assistant_reply: str,
    model: str,
    settings: Settings,
) -> MemoryConsolidationResult:
    """Run Extract -> Search -> Reconcile -> Commit in an isolated short DB session."""
    result = MemoryConsolidationResult()
    try:
        facts = await extract_candidate_facts(
            user_prompt=user_prompt,
            assistant_reply=assistant_reply,
            model=model,
            settings=settings,
        )
        if not facts:
            return result

        async with async_session_factory() as session:
            for fact in facts:
                existing = await search_user_memories(
                    session=session,
                    user_id=user_id,
                    query=fact.content,
                    settings=settings,
                    top_k=5,
                )
                decision = await reconcile_fact_with_existing(
                    fact=fact,
                    existing=existing,
                    model=model,
                    settings=settings,
                )
                await _apply_memory_decision(
                    session=session,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    decision=decision,
                    settings=settings,
                    result=result,
                )
            if result.added or result.updated or result.deleted:
                await session.commit()
    except (LLMError, RAGError, Exception) as exc:
        logger.warning("Background memory consolidation failed: %s", exc)
    return result


def schedule_memory_consolidation(
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_prompt: str,
    assistant_reply: str,
    model: str,
    settings: Settings,
) -> asyncio.Task[MemoryConsolidationResult]:
    """Schedule non-blocking memory consolidation with strong task reference tracking."""
    task = asyncio.create_task(
        consolidate_turn_memories(
            user_id=user_id,
            conversation_id=conversation_id,
            user_prompt=user_prompt,
            assistant_reply=assistant_reply,
            model=model,
            settings=settings,
        )
    )
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task
