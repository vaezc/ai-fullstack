from dataclasses import asdict, dataclass
from typing import Any

from app.services.agent import RetrievedMemory, build_memory_context
from app.services.llm import estimate_tokens
from app.services.rag import RetrievedChunk, build_rag_context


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _msg_tokens(content: str) -> int:
    return estimate_tokens(content) + 4


def assemble_budgeted_context(
    *,
    system_prompt: str,
    memories: list[RetrievedMemory],
    rag_chunks: list[RetrievedChunk],
    history_messages: list[dict[str, str]],
    max_context_tokens: int = 6000,
    memory_ratio: float = 0.12,
    rag_ratio: float = 0.38,
) -> tuple[
    list[dict[str, Any]],
    list[RetrievedChunk],
    list[RetrievedMemory],
    ContextBudgetReport,
]:
    """Assemble LLM prompt messages under a strict Token Budget with priority-tiered truncation.

    Priority order:
      1. Base system prompt (always kept)
      2. Latest user message (always kept)
      3. Long-term memories (highest similarity first, capped by memory_ratio)
      4. RAG retrieved chunks (highest RRF score first, capped by rag_ratio)
      5. Older conversation history turns (newest kept first, oldest trimmed FIFO)
    """
    budget = max(256, int(max_context_tokens))
    prompt_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    system_tokens = _msg_tokens(system_prompt)
    remaining = max(0, budget - system_tokens)

    # Reserve space for the newest user message so it is never truncated out.
    latest_msg: dict[str, str] | None = history_messages[-1] if history_messages else None
    older_history = history_messages[:-1] if latest_msg is not None else []
    latest_tokens = _msg_tokens(latest_msg["content"]) if latest_msg is not None else 0
    remaining_for_context = max(0, remaining - latest_tokens)

    # 1. Select long-term memories within memory budget cap.
    memory_cap = min(remaining_for_context, max(64, int(budget * memory_ratio)))
    selected_memories: list[RetrievedMemory] = []
    memory_tokens = 0
    memory_header = "以下是该用户的跨会话长期记忆（偏好/背景），请在回答时自然遵循：\n"
    for item in memories:
        candidate = [*selected_memories, item]
        block = memory_header + build_memory_context(candidate)
        toks = _msg_tokens(block)
        if toks <= memory_cap or not selected_memories and toks <= remaining_for_context:
            selected_memories.append(item)
            memory_tokens = toks
        else:
            break
    dropped_memories = len(memories) - len(selected_memories)
    if selected_memories:
        prompt_messages.append(
            {"role": "system", "content": memory_header + build_memory_context(selected_memories)}
        )
        remaining_for_context = max(0, remaining_for_context - memory_tokens)

    # 2. Select RAG chunks within RAG budget cap.
    rag_cap = min(remaining_for_context, max(128, int(budget * rag_ratio)))
    selected_chunks: list[RetrievedChunk] = []
    rag_tokens = 0
    rag_header = "请优先基于以下知识库检索片段回答用户问题，并在回答中标注引用编号（如 [1]）：\n\n"
    for chunk in rag_chunks:
        candidate = [*selected_chunks, chunk]
        block = rag_header + build_rag_context(candidate)
        toks = _msg_tokens(block)
        if toks <= rag_cap or (not selected_chunks and toks <= remaining_for_context):
            selected_chunks.append(chunk)
            rag_tokens = toks
        else:
            break
    dropped_rag = len(rag_chunks) - len(selected_chunks)
    if selected_chunks:
        prompt_messages.append(
            {"role": "system", "content": rag_header + build_rag_context(selected_chunks)}
        )
        remaining_for_context = max(0, remaining_for_context - rag_tokens)

    # 3. Fill remaining budget with newest-first older history turns.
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
    if latest_msg is not None:
        prompt_messages.append({"role": latest_msg["role"], "content": latest_msg["content"]})

    history_tokens = older_tokens + latest_tokens
    used_tokens = system_tokens + memory_tokens + rag_tokens + history_tokens
    utilization = round(min(100.0, (used_tokens / budget) * 100.0), 1)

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
    )
    return prompt_messages, selected_chunks, selected_memories, report
