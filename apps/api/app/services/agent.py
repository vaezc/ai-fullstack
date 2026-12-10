import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import UserMemory
from app.services.rag import RAGError, embed_texts


@dataclass(slots=True)
class RetrievedMemory:
    id: uuid.UUID
    category: str
    content: str
    score: float


@dataclass(slots=True)
class ToolProposal:
    tool_name: str
    tool_args: dict[str, Any]
    reason: str
    summary_text: str


_MEMORY_PATTERNS = [
    re.compile(r"^(?:请|帮我|以后请|以后)?(?:记住|记一下|保存记忆)[:：,\s]*(.+)$", re.IGNORECASE | re.DOTALL),
    re.compile(r"^(?:please\s+)?remember(?:\s+that)?[:：\s]+(.+)$", re.IGNORECASE | re.DOTALL),
]

_NOTE_PATTERNS = [
    re.compile(r"^(?:请|帮我)?(?:保存到知识库|写入知识库|存入知识库)[:：,\s]*(.+)$", re.IGNORECASE | re.DOTALL),
]


def detect_hitl_tool_proposal(user_text: str) -> ToolProposal | None:
    """Detect sensitive write-tool intents that require Human-in-the-Loop approval."""
    trimmed = user_text.strip()
    if not trimmed:
        return None

    for pattern in _MEMORY_PATTERNS:
        match = pattern.match(trimmed)
        if match:
            fact = match.group(1).strip()
            if fact:
                return ToolProposal(
                    tool_name="save_user_memory",
                    tool_args={"category": "preference", "content": fact[:500]},
                    reason="写入跨会话长期记忆（user_memories）属于持久化状态变更，已暂停并等待你的审批。",
                    summary_text=f"计划将以下内容写入你的长期记忆：「{fact[:120]}」",
                )

    for pattern in _NOTE_PATTERNS:
        match = pattern.match(trimmed)
        if match:
            note_body = match.group(1).strip()
            if note_body:
                return ToolProposal(
                    tool_name="save_knowledge_note",
                    tool_args={"filename": "agent-note.md", "content": note_body[:4000]},
                    reason="向 pgvector 知识库（documents）写入新文档属于持久化操作，已暂停并等待你的审批。",
                    summary_text=f"计划将以下笔记切片并写入知识库（agent-note.md）：「{note_body[:120]}」",
                )

    return None


async def search_user_memories(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    settings: Settings,
    top_k: int = 3,
) -> list[RetrievedMemory]:
    """Retrieve relevant cross-thread long-term memories for the user via pgvector."""
    trimmed = query.strip()
    if not trimmed:
        return []

    try:
        vectors, _provider = await embed_texts([trimmed], settings)
        query_vector = vectors[0]
    except RAGError:
        return []

    if any(query_vector):
        distance_expr = UserMemory.embedding.cosine_distance(query_vector)
        stmt = (
            select(
                UserMemory.id,
                UserMemory.category,
                UserMemory.content,
                distance_expr.label("distance"),
            )
            .where(
                UserMemory.user_id == user_id,
                UserMemory.embedding.is_not(None),
            )
            .order_by(distance_expr.asc(), UserMemory.created_at.desc())
            .limit(top_k)
        )
        rows = (await session.execute(stmt)).all()
        return [
            RetrievedMemory(
                id=row.id,
                category=row.category,
                content=row.content,
                score=round(max(0.0, 1.0 - float(row.distance or 1.0)), 4),
            )
            for row in rows
        ]

    fallback_stmt = (
        select(UserMemory)
        .where(UserMemory.user_id == user_id)
        .order_by(UserMemory.created_at.desc())
        .limit(top_k)
    )
    fallback_rows = (await session.execute(fallback_stmt)).scalars().all()
    return [
        RetrievedMemory(id=item.id, category=item.category, content=item.content, score=0.5)
        for item in fallback_rows
    ]


def build_memory_context(memories: list[RetrievedMemory]) -> str:
    """Format cross-thread long-term memories into a compact system prompt block."""
    lines = [f"- ({item.category}) {item.content}" for item in memories]
    return "\n".join(lines)
