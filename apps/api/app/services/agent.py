import json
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
    re.compile(
        r"^(?:(?:请|麻烦|可以|能不能|以后|帮我)\s*)*"
        r"(?:(?:记住|记一下|记下来)(?:到?(?:我的)?(?:长期)?记忆(?:里|中)?)?|"
        r"(?:保存|写入|存入)到?(?:我的)?(?:长期)?记忆(?:里|中)?)"
        r"[:：,\s]*(.+)$",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(r"^(?:please\s+)?remember(?:\s+that)?[:：\s]+(.+)$", re.IGNORECASE | re.DOTALL),
]

_NOTE_PATTERNS = [
    re.compile(
        r"^(?:(?:请|麻烦|可以|能不能|帮我)\s*)*"
        r"(?:保存到知识库|写入知识库|存入知识库)[:：,\s]*(.+)$",
        re.IGNORECASE | re.DOTALL,
    ),
]


HITL_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "save_user_memory",
            "description": (
                "当用户在自然对话中明确透露跨会话长期有效的个人身份、称呼、职业背景、"
                "长期回答风格或技术栈偏好时调用，用于发起人工审批后写入长期记忆。"
                "普通问答、一次性任务或已在长期记忆中存在的内容不要调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["preference", "profile", "fact"],
                        "description": "记忆分类：preference（回答偏好）、profile（身份/技术栈背景）、fact（长期事实）。",
                    },
                    "content": {
                        "type": "string",
                        "description": "提炼后的简洁中文长期记忆内容（不超过 200 字）。",
                    },
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_knowledge_note",
            "description": (
                "仅当用户明确希望把某段笔记、规范或总结沉淀保存到个人知识库时调用。"
                "普通聊天不要调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "description": "建议的 Markdown 文件名，例如 architecture-note.md。",
                    },
                    "content": {
                        "type": "string",
                        "description": "要存入知识库的完整 Markdown 文本内容。",
                    },
                },
                "required": ["content"],
            },
        },
    },
]


def build_tool_proposal_from_call(tool_name: str, raw_arguments: str) -> ToolProposal | None:
    """Validate an LLM function-calling payload and convert it into a HITL ToolProposal."""
    try:
        parsed = json.loads(raw_arguments) if raw_arguments.strip() else {}
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None

    if tool_name == "save_user_memory":
        content = str(parsed.get("content") or "").strip()
        if not content:
            return None
        category = str(parsed.get("category") or "preference").strip()
        if category not in {"preference", "profile", "fact"}:
            category = "preference"
        return ToolProposal(
            tool_name="save_user_memory",
            tool_args={"category": category, "content": content[:500]},
            reason="模型语义识别到长期有效偏好/背景，写入跨会话长期记忆（user_memories）需经你审批。",
            summary_text=f"模型建议将以下内容写入你的长期记忆：「{content[:120]}」",
        )

    if tool_name == "save_knowledge_note":
        content = str(parsed.get("content") or "").strip()
        if not content:
            return None
        filename = str(parsed.get("filename") or "agent-note.md").strip()[:120] or "agent-note.md"
        return ToolProposal(
            tool_name="save_knowledge_note",
            tool_args={"filename": filename, "content": content[:4000]},
            reason="模型建议将内容切片并写入 pgvector 知识库（documents），持久化前需经你审批。",
            summary_text=f"模型建议将以下笔记写入知识库（{filename}）：「{content[:120]}」",
        )

    return None


def build_tool_proposal_from_calls(calls: list[tuple[str, str]]) -> ToolProposal | None:
    """Convert one or more LLM tool_calls into a single HITL ToolProposal (merging parallel memory writes)."""
    proposals = [
        prop
        for name, raw_args in calls
        if (prop := build_tool_proposal_from_call(name, raw_args)) is not None
    ]
    if not proposals:
        return None

    memory_proposals = [p for p in proposals if p.tool_name == "save_user_memory"]
    if len(memory_proposals) > 1:
        merged_content = "；".join(p.tool_args["content"] for p in memory_proposals)[:500]
        return ToolProposal(
            tool_name="save_user_memory",
            tool_args={"category": memory_proposals[0].tool_args["category"], "content": merged_content},
            reason="模型语义识别到长期有效偏好/背景，写入跨会话长期记忆（user_memories）需经你审批。",
            summary_text=f"模型建议将以下内容写入你的长期记忆：「{merged_content[:120]}」",
        )

    return proposals[0]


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
