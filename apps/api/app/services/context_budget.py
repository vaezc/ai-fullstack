from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from app.core.config import Settings
from app.db.session import async_session_factory
from app.models import Message
from app.services.agent import RetrievedMemory, build_memory_context
from app.services.llm import estimate_tokens, stream_chat_completion
from app.services.rag import RetrievedChunk, build_rag_context
from app.services.skills import AgentSkill, build_skills_context

logger = logging.getLogger(__name__)

COMPACTION_METADATA_TYPE = "context_compaction"
DEFAULT_COMPACTION_WATERMARK = 0.80
MIN_HISTORY_TURNS_FOR_COMPACTION = 4
_COMPACTION_USER_PROMPT = (
    "请将以上对话中的所有关键事实、用户偏好、制度条款结论、已提或待办工单信息以及未完成事项，"
    "压缩成一段不超过 600 字的结构化中文摘要（直接输出摘要正文，不要寒暄），"
    "用于开启新一轮低成本上下文并保持对话连续性。"
)

_background_compaction_tasks: set[asyncio.Task[Any]] = set()


@dataclass(slots=True)
class ContextBudgetReport:
    max_tokens: int
    used_tokens: int
    system_tokens: int
    memory_tokens: int
    rag_tokens: int
    history_tokens: int
    dropped_memory_count: int = 0
    dropped_rag_count: int = 0
    dropped_history_count: int = 0
    utilization_pct: float = 0.0
    static_prefix_tokens: int = 0
    dynamic_tail_tokens: int = 0
    prefix_cache_eligible_pct: float = 0.0
    compaction_summary_tokens: int = 0
    has_summary: bool = False
    needs_compaction: bool = False
    skill_tokens: int = 0
    loaded_skills: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _msg_tokens(content: str) -> int:
    return estimate_tokens(content) + 4


def is_compaction_anchor_message(role: str, metadata_json: dict[str, Any] | None) -> bool:
    return (
        role == "system"
        and isinstance(metadata_json, dict)
        and metadata_json.get("type") == COMPACTION_METADATA_TYPE
    )


def extract_active_compaction_window(
    ordered_messages: Sequence[Any],
) -> tuple[str | None, list[dict[str, str]]]:
    """Return the latest persisted compaction summary and only the turns created after it.

    Full history stays untouched in PostgreSQL for UI display and on-demand lookup;
    only the active window (latest summary + subsequent turns) is sent to the LLM.
    """
    latest_summary: str | None = None
    start_idx = 0
    for idx, item in enumerate(ordered_messages):
        role = getattr(item, "role", None)
        meta = getattr(item, "metadata_json", None)
        if is_compaction_anchor_message(str(role or ""), meta):
            content = str(getattr(item, "content", "") or "").strip()
            if content:
                latest_summary = content
                start_idx = idx + 1

    active_history = [
        {"role": item.role, "content": item.content}
        for item in ordered_messages[start_idx:]
        if getattr(item, "role", None) in {"user", "assistant"}
    ]
    return latest_summary, active_history


def assemble_budgeted_context(
    *,
    system_prompt: str,
    memories: list[RetrievedMemory],
    rag_chunks: list[RetrievedChunk],
    history_messages: list[dict[str, str]],
    max_context_tokens: int = 6000,
    memory_ratio: float = 0.12,
    rag_ratio: float = 0.38,
    conversation_summary: str | None = None,
    compaction_watermark: float = DEFAULT_COMPACTION_WATERMARK,
    dynamic_skills: list[AgentSkill] | None = None,
) -> tuple[
    list[dict[str, Any]],
    list[RetrievedChunk],
    list[RetrievedMemory],
    ContextBudgetReport,
]:
    """Assemble LLM prompt messages under a strict Token Budget with Prefix-Cache-friendly layout.

    Layout order (static prefix first -> append-only history -> dynamic tail last):
      1. Base system prompt (always static, anchors KV / Prefix Cache)
      2. Optional persisted compaction summary (stable across turns until next watermark compaction)
      3. Older conversation history turns (append-only; oldest trimmed only if over budget)
      4. Dynamic per-turn context block (recalled long-term memories + hybrid RAG chunks)
      5. Latest user message (always kept verbatim as the final message)

    Putting dynamic per-turn memories and RAG chunks AFTER stable history preserves
    byte-for-byte prefix identity for [system_prompt + summary + older_history],
    maximizing provider Prefix Cache (KV Cache) hit rate and reducing TTFT/cost.
    """
    budget = max(256, int(max_context_tokens))
    prompt_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    system_tokens = _msg_tokens(system_prompt)
    remaining = max(0, budget - system_tokens)

    # Optional fixed summary from a previous cache-warm compaction checkpoint.
    summary_text = (conversation_summary or "").strip()
    summary_block = ""
    compaction_summary_tokens = 0
    if summary_text:
        summary_block = f"【历史对话压缩摘要】\n{summary_text}"
        summary_toks = _msg_tokens(summary_block)
        if summary_toks <= max(64, int(budget * 0.25)) and summary_toks <= remaining:
            prompt_messages.append({"role": "system", "content": summary_block})
            compaction_summary_tokens = summary_toks
            remaining = max(0, remaining - compaction_summary_tokens)

    # Reserve space for the newest user message so it is never truncated out.
    latest_msg: dict[str, str] | None = history_messages[-1] if history_messages else None
    older_history = history_messages[:-1] if latest_msg is not None else []
    latest_tokens = _msg_tokens(latest_msg["content"]) if latest_msg is not None else 0
    remaining_for_context = max(0, remaining - latest_tokens)

    # 1. Select long-term memories within memory budget cap (placed in dynamic tail later).
    memory_cap = min(remaining_for_context, max(64, int(budget * memory_ratio)))
    selected_memories: list[RetrievedMemory] = []
    memory_tokens = 0
    memory_header = "以下是该用户的跨会话长期记忆（偏好/背景），请在回答时自然遵循：\n"
    memory_block = ""
    for item in memories:
        candidate = [*selected_memories, item]
        block = memory_header + build_memory_context(candidate)
        toks = _msg_tokens(block)
        if toks <= memory_cap or (not selected_memories and toks <= remaining_for_context):
            selected_memories.append(item)
            memory_tokens = toks
            memory_block = block
        else:
            break
    dropped_memories = len(memories) - len(selected_memories)
    if selected_memories:
        remaining_for_context = max(0, remaining_for_context - memory_tokens)

    # 2. Select RAG chunks within RAG budget cap (placed in dynamic tail later).
    rag_cap = min(remaining_for_context, max(128, int(budget * rag_ratio)))
    selected_chunks: list[RetrievedChunk] = []
    rag_tokens = 0
    rag_header = "请优先基于以下知识库检索片段回答用户问题，并在回答中标注引用编号（如 [1]）：\n\n"
    rag_block = ""
    for chunk in rag_chunks:
        candidate = [*selected_chunks, chunk]
        block = rag_header + build_rag_context(candidate)
        toks = _msg_tokens(block)
        if toks <= rag_cap or (not selected_chunks and toks <= remaining_for_context):
            selected_chunks.append(chunk)
            rag_tokens = toks
            rag_block = block
        else:
            break
    dropped_rag = len(rag_chunks) - len(selected_chunks)
    if selected_chunks:
        remaining_for_context = max(0, remaining_for_context - rag_tokens)

    # 2b. Select on-demand dynamic skills within a small budget cap (placed in dynamic tail later
    #     so static [system_prompt + summary + older_history] stays byte-for-byte identical).
    selected_skills: list[AgentSkill] = []
    skill_tokens = 0
    skill_block = ""
    if dynamic_skills:
        skill_cap = min(remaining_for_context, max(96, int(budget * 0.12)))
        for skill in dynamic_skills:
            candidate = [*selected_skills, skill]
            block = build_skills_context(candidate)
            toks = _msg_tokens(block)
            if toks <= skill_cap:
                selected_skills.append(skill)
                skill_tokens = toks
                skill_block = block
            else:
                break
        if selected_skills:
            remaining_for_context = max(0, remaining_for_context - skill_tokens)

    # 3. Fill remaining budget with newest-first older history turns (placed BEFORE dynamic tail).
    kept_older_reversed: list[dict[str, str]] = []
    older_tokens = 0
    for msg in reversed(older_history):
        toks = _msg_tokens(msg["content"])
        if older_tokens + toks <= remaining_for_context:
            kept_older_reversed.append(msg)
            older_tokens += toks
        else:
            break
    kept_older = list(reversed(kept_older_reversed))
    dropped_history = len(older_history) - len(kept_older)

    for msg in kept_older:
        prompt_messages.append({"role": msg["role"], "content": msg["content"]})

    # 4. Append per-turn dynamic context AFTER stable history to preserve Prefix Cache.
    dynamic_parts: list[str] = []
    if skill_block:
        dynamic_parts.append(skill_block)
    if memory_block:
        dynamic_parts.append(memory_block)
    if rag_block:
        dynamic_parts.append(rag_block)
    if dynamic_parts:
        prompt_messages.append({"role": "system", "content": "\n\n".join(dynamic_parts)})

    # 5. Append latest user message verbatim.
    if latest_msg is not None:
        prompt_messages.append({"role": latest_msg["role"], "content": latest_msg["content"]})

    history_tokens = older_tokens + latest_tokens
    static_prefix_tokens = system_tokens + compaction_summary_tokens + older_tokens
    dynamic_tail_tokens = skill_tokens + memory_tokens + rag_tokens + latest_tokens
    used_tokens = static_prefix_tokens + dynamic_tail_tokens
    utilization = round(min(100.0, (used_tokens / budget) * 100.0), 1)
    prefix_cache_eligible_pct = (
        round((static_prefix_tokens / used_tokens) * 100.0, 1) if used_tokens > 0 else 0.0
    )
    needs_compaction = (
        len(older_history) >= MIN_HISTORY_TURNS_FOR_COMPACTION
        and (dropped_history > 0 or (used_tokens / budget) >= compaction_watermark)
    )

    report = ContextBudgetReport(
        max_tokens=budget,
        used_tokens=used_tokens,
        system_tokens=system_tokens,
        memory_tokens=memory_tokens,
        rag_tokens=rag_tokens,
        history_tokens=history_tokens,
        dropped_memory_count=dropped_memories,
        dropped_rag_count=dropped_rag,
        dropped_history_count=dropped_history,
        utilization_pct=utilization,
        static_prefix_tokens=static_prefix_tokens,
        dynamic_tail_tokens=dynamic_tail_tokens,
        prefix_cache_eligible_pct=prefix_cache_eligible_pct,
        compaction_summary_tokens=compaction_summary_tokens,
        has_summary=compaction_summary_tokens > 0,
        needs_compaction=needs_compaction,
        skill_tokens=skill_tokens,
        loaded_skills=[s.name for s in selected_skills],
    )
    return prompt_messages, selected_chunks, selected_memories, report


def build_cache_warm_compaction_messages(
    *,
    prompt_messages: list[dict[str, Any]],
    assistant_reply: str,
) -> list[dict[str, Any]]:
    """Append a tail-only summarization prompt onto the warm turn prefix.

    Because the exact prefix sent in the just-finished turn is kept byte-for-byte
    intact, provider KV / Prefix Cache hits on the entire conversation prefix during
    compaction instead of paying full uncached prefill cost.
    """
    compaction_messages = [dict(item) for item in prompt_messages]
    reply_text = assistant_reply.strip()
    if reply_text:
        compaction_messages.append({"role": "assistant", "content": reply_text})
    compaction_messages.append({"role": "user", "content": _COMPACTION_USER_PROMPT})
    return compaction_messages


async def run_cache_warm_compaction(
    *,
    conversation_id: uuid.UUID,
    compacted_up_to_message_id: uuid.UUID,
    prompt_messages: list[dict[str, Any]],
    assistant_reply: str,
    model: str,
    settings: Settings,
) -> str | None:
    """Execute a cache-warm tail compaction call and persist a system summary anchor."""
    compaction_messages = build_cache_warm_compaction_messages(
        prompt_messages=prompt_messages,
        assistant_reply=assistant_reply,
    )
    parts: list[str] = []
    try:
        async for chunk in stream_chat_completion(
            messages=compaction_messages,
            model=model,
            settings=settings,
            rag_enabled=False,
            citations=None,
            tools=None,
            max_tokens=512,
        ):
            if chunk.delta:
                parts.append(chunk.delta)
    except Exception:
        logger.warning(
            "Cache-warm context compaction failed for conversation=%s; degrading gracefully.",
            conversation_id,
            exc_info=True,
        )
        return None

    summary = "".join(parts).strip()
    if not summary:
        return None

    async with async_session_factory() as session:
        session.add(
            Message(
                conversation_id=conversation_id,
                role="system",
                content=summary[:2000],
                metadata_json={
                    "type": COMPACTION_METADATA_TYPE,
                    "compacted_up_to_message_id": str(compacted_up_to_message_id),
                    "source_message_count": len(prompt_messages),
                },
            )
        )
        await session.commit()
    return summary


def schedule_context_compaction(
    *,
    conversation_id: uuid.UUID,
    compacted_up_to_message_id: uuid.UUID,
    prompt_messages: list[dict[str, Any]],
    assistant_reply: str,
    model: str,
    settings: Settings,
) -> None:
    """Fire-and-forget background task for watermark-triggered cache-warm compaction."""
    task = asyncio.create_task(
        run_cache_warm_compaction(
            conversation_id=conversation_id,
            compacted_up_to_message_id=compacted_up_to_message_id,
            prompt_messages=prompt_messages,
            assistant_reply=assistant_reply,
            model=model,
            settings=settings,
        )
    )
    _background_compaction_tasks.add(task)
    task.add_done_callback(_background_compaction_tasks.discard)
