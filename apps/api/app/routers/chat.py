import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import desc, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.deps import require_authenticated_user
from app.core.observability import current_trace, record_step, trace_payload
from app.core.rate_limit import enforce_llm_quota
from app.db.session import async_session_factory, get_db
from app.models import AgentRun, Conversation, Message, TokenUsageLog, User
from app.schemas.chat import (
    ChatStreamRequest,
    ConversationCreate,
    ConversationDeleteResponse,
    ConversationListResponse,
    ConversationRead,
    ConversationResponse,
    MessageListResponse,
    MessageRead,
)
from app.services.agent import (
    AGENT_TOOLS_SCHEMA,
    HITL_TOOLS_SCHEMA,
    HITL_WRITE_TOOL_NAMES,
    READ_ONLY_TOOL_NAMES,
    ToolProposal,
    build_tool_proposal_from_calls,
    detect_hitl_tool_proposal,
    execute_read_only_tool,
    search_user_memories,
)
from app.services.context_budget import (
    assemble_budgeted_context,
    extract_active_compaction_window,
    is_compaction_anchor_message,
    schedule_context_compaction,
)
from app.services.llm import (
    LLMError,
    LLMToolCall,
    LLMUsage,
    estimate_messages_tokens,
    estimate_tokens,
    resolve_provider,
    stream_chat_completion,
)
from app.services.memory_writer import schedule_memory_consolidation
from app.services.rag import RAGError, build_citation_preview, search_user_chunks
from app.services.skills import select_dynamic_skills
from app.services.ui_compiler import UI_WIDGET_SYSTEM_GUIDANCE, StreamingUiCompiler

router = APIRouter(prefix="/conversations", tags=["chat"])

DEFAULT_CONVERSATION_TITLES = {"新对话", "New Conversation"}
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def _format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _sse_response(stream: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(stream, media_type="text/event-stream", headers=SSE_HEADERS)


def _derive_title(content: str) -> str:
    single_line = " ".join(content.split())
    if len(single_line) <= 24:
        return single_line
    return f"{single_line[:24]}…"


async def _get_owned_conversation(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Conversation:
    """Fetch a conversation strictly scoped to user_id, raising 404 if absent or not owned."""
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user_id,
    )
    conversation = (await session.execute(stmt)).scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail="会话不存在或无权访问。")
    return conversation


async def _safe_rollback(session: AsyncSession) -> None:
    try:
        await session.rollback()
    except (SQLAlchemyError, OSError):
        pass


async def _persist_assistant_result(
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    content: str,
    model: str,
    provider: str,
    rag_enabled: bool,
    aborted: bool,
    usage: LLMUsage,
    citations: list[dict[str, Any]],
    tool_steps: list[dict[str, Any]] | None = None,
    context_budget: dict[str, Any] | None = None,
    ui_widgets: list[dict[str, Any]] | None = None,
) -> uuid.UUID:
    """Phase-2 short DB transaction: persist assistant reply and token usage after SSE finishes."""
    async with async_session_factory() as persist_session:
        metadata: dict[str, Any] = {
            "model": model,
            "provider": provider,
            "rag_enabled": rag_enabled,
            "aborted": aborted,
            "citations": citations,
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
        }
        if tool_steps:
            metadata["tool_steps"] = tool_steps
        if context_budget:
            metadata["context_budget"] = context_budget
        if ui_widgets:
            metadata["ui_widgets"] = ui_widgets

        assistant_message = Message(
            conversation_id=conversation_id,
            role="assistant",
            content=content,
            metadata_json=metadata,
        )
        persist_session.add(assistant_message)
        await persist_session.flush()

        usage_log = TokenUsageLog(
            user_id=user_id,
            conversation_id=conversation_id,
            message_id=assistant_message.id,
            model=model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
        )
        persist_session.add(usage_log)
        await persist_session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(updated_at=datetime.now(timezone.utc))
        )
        await persist_session.commit()
        return assistant_message.id


async def _handle_hitl_interrupt(
    *,
    session: AsyncSession,
    tool_proposal: ToolProposal,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    conversation_title: str,
    user_message_id: uuid.UUID,
    user_prompt: str,
    effective_model: str,
    provider: str,
    rag_enabled: bool,
    request_id: str,
) -> StreamingResponse:
    """Checkpoint a sensitive tool proposal to agent_runs, release DB, and emit an interrupt SSE."""
    agent_run = AgentRun(
        user_id=user_id,
        conversation_id=conversation_id,
        status="waiting_approval",
        pending_tool_name=tool_proposal.tool_name,
        pending_tool_args=tool_proposal.tool_args,
        checkpoint_json={
            "user_message_id": str(user_message_id),
            "user_prompt": user_prompt,
            "model": effective_model,
            "rag_enabled": rag_enabled,
        },
    )
    session.add(agent_run)
    await session.flush()

    interrupt_payload = {
        "run_id": str(agent_run.id),
        "status": "waiting_approval",
        "tool_name": tool_proposal.tool_name,
        "tool_args": tool_proposal.tool_args,
        "reason": tool_proposal.reason,
    }
    interrupt_msg = Message(
        conversation_id=conversation_id,
        role="assistant",
        content=tool_proposal.summary_text,
        metadata_json={
            "model": effective_model,
            "provider": provider,
            "interrupt": interrupt_payload,
        },
    )
    session.add(interrupt_msg)
    await session.flush()
    await session.commit()
    interrupt_msg_id = str(interrupt_msg.id)
    await session.close()

    async def interrupt_stream() -> AsyncIterator[str]:
        yield _format_sse(
            "meta",
            {
                "request_id": request_id,
                "conversation_id": str(conversation_id),
                "conversation_title": conversation_title,
                "user_message_id": str(user_message_id),
                "model": effective_model,
                "provider": provider,
                "rag_enabled": rag_enabled,
                "citations": [],
                "memories": [],
            },
        )
        yield _format_sse(
            "interrupt",
            {
                **interrupt_payload,
                "message_id": interrupt_msg_id,
                "summary": tool_proposal.summary_text,
                "request_id": request_id,
            },
        )
        yield _format_sse(
            "done",
            {
                "message_id": interrupt_msg_id,
                "conversation_id": str(conversation_id),
                "conversation_title": conversation_title,
                "model": effective_model,
                "provider": provider,
                "interrupted": True,
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "chunk_count": 0,
                "duration_ms": 1.0,
                "request_id": request_id,
            },
        )

    return _sse_response(interrupt_stream())


async def _assemble_prompt_context(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    query: str,
    rag_enabled: bool,
    settings: Settings,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Load recent history, cross-thread memories, and hybrid RAG chunks under a Token Budget."""
    history_stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(desc(Message.created_at), desc(Message.id))
        .limit(settings.llm_context_messages)
    )
    recent_messages = list(reversed((await session.execute(history_stmt)).scalars().all()))
    conversation_summary, history_dicts = extract_active_compaction_window(recent_messages)

    recalled_memories = await search_user_memories(
        session=session,
        user_id=user_id,
        query=query,
        settings=settings,
        top_k=3,
    )

    matched_chunks = []
    if rag_enabled:
        try:
            retrieved_chunks, _embedding_provider = await search_user_chunks(
                session=session,
                user_id=user_id,
                query=query,
                settings=settings,
            )
            matched_chunks = [chunk for chunk in retrieved_chunks if chunk.score > 0.0]
        except RAGError:
            matched_chunks = []

    full_system_prompt = f"{settings.llm_system_prompt}\n\n{UI_WIDGET_SYSTEM_GUIDANCE}"
    dynamic_skills = select_dynamic_skills(query, has_rag_chunks=bool(matched_chunks))
    prompt_messages, selected_chunks, selected_memories, budget_report = assemble_budgeted_context(
        system_prompt=full_system_prompt,
        memories=recalled_memories,
        rag_chunks=matched_chunks,
        history_messages=history_dicts,
        max_context_tokens=settings.llm_max_context_tokens,
        conversation_summary=conversation_summary,
        dynamic_skills=dynamic_skills,
    )
    budget_dict = budget_report.to_dict()
    record_step(
        "context.budgeted",
        statement=(
            f"used={budget_report.used_tokens}/{budget_report.max_tokens} "
            f"prefix_cache_pct={budget_report.prefix_cache_eligible_pct}% "
            f"skills={budget_report.loaded_skills} "
            f"needs_compaction={budget_report.needs_compaction} "
            f"dropped_history={budget_report.dropped_history_count} "
            f"dropped_rag={budget_report.dropped_rag_count}"
        ),
    )

    memories_payload = [
        {
            "id": str(item.id),
            "category": item.category,
            "content": item.content,
            "score": item.score,
        }
        for item in selected_memories
    ]
    citations = [
        {
            "chunk_id": str(chunk.chunk_id),
            "document_id": str(chunk.document_id),
            "filename": chunk.filename,
            "chunk_index": chunk.chunk_index,
            "score": chunk.score,
            "preview": build_citation_preview(chunk),
            "page_number": chunk.page_number,
            "block_type": chunk.block_type,
            "bbox": chunk.bbox,
            "vector_score": chunk.vector_score,
            "lexical_score": chunk.lexical_score,
            "vector_rank": chunk.vector_rank,
            "lexical_rank": chunk.lexical_rank,
            "retrieval_mode": chunk.retrieval_mode,
        }
        for chunk in selected_chunks
    ]
    return prompt_messages, citations, memories_payload, budget_dict


async def _persist_hitl_interrupt(
    *,
    tool_proposal: ToolProposal,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_message_id: uuid.UUID,
    user_prompt: str,
    effective_model: str,
    provider: str,
    rag_enabled: bool,
) -> tuple[dict[str, Any], str]:
    """Persist an AgentRun checkpoint & interrupt message in a short standalone DB transaction."""
    async with async_session_factory() as interrupt_session:
        agent_run = AgentRun(
            user_id=user_id,
            conversation_id=conversation_id,
            status="waiting_approval",
            pending_tool_name=tool_proposal.tool_name,
            pending_tool_args=tool_proposal.tool_args,
            checkpoint_json={
                "user_message_id": str(user_message_id),
                "user_prompt": user_prompt,
                "model": effective_model,
                "rag_enabled": rag_enabled,
            },
        )
        interrupt_session.add(agent_run)
        await interrupt_session.flush()

        interrupt_payload = {
            "run_id": str(agent_run.id),
            "status": "waiting_approval",
            "tool_name": tool_proposal.tool_name,
            "tool_args": tool_proposal.tool_args,
            "reason": tool_proposal.reason,
        }
        interrupt_msg = Message(
            conversation_id=conversation_id,
            role="assistant",
            content=tool_proposal.summary_text,
            metadata_json={
                "model": effective_model,
                "provider": provider,
                "interrupt": interrupt_payload,
            },
        )
        interrupt_session.add(interrupt_msg)
        await interrupt_session.flush()
        await interrupt_session.commit()
        return interrupt_payload, str(interrupt_msg.id)


async def _stream_and_persist_reply(
    *,
    request: Request,
    request_id: str,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    conversation_title: str,
    user_message_id: uuid.UUID,
    user_prompt: str,
    effective_model: str,
    provider: str,
    rag_enabled: bool,
    prompt_messages: list[dict[str, Any]],
    citations: list[dict[str, Any]],
    memories_payload: list[dict[str, Any]],
    context_budget: dict[str, Any] | None,
    settings: Settings,
) -> AsyncIterator[str]:
    """Run bounded multi-step ReAct Agent loop over SSE with no open DB connection, then persist."""
    started = time.perf_counter()
    parts: list[str] = []
    chunk_count = 0
    final_model = effective_model
    total_prompt_tokens = 0
    total_completion_tokens = 0
    has_observed_usage = False
    semantic_proposal: ToolProposal | None = None
    was_aborted = False
    stream_error: str | None = None
    persist_error: str | None = None

    loop_messages: list[dict[str, Any]] = list(prompt_messages)
    merged_citations: list[dict[str, Any]] = list(citations)
    seen_citation_ids = {str(c.get("chunk_id")) for c in merged_citations}
    tool_steps_log: list[dict[str, Any]] = []
    ui_compiler = StreamingUiCompiler()
    max_steps = max(1, int(settings.agent_max_steps))

    yield _format_sse(
        "meta",
        {
            "request_id": request_id,
            "conversation_id": str(conversation_id),
            "conversation_title": conversation_title,
            "user_message_id": str(user_message_id),
            "model": effective_model,
            "provider": provider,
            "rag_enabled": rag_enabled,
            "citations": merged_citations,
            "memories": memories_payload,
            "context_budget": context_budget,
        },
    )

    try:
        for step in range(1, max_steps + 1):
            step_parts: list[str] = []
            step_tool_calls: list[LLMToolCall] = []
            step_usage: LLMUsage | None = None
            active_tools = AGENT_TOOLS_SCHEMA if step < max_steps else HITL_TOOLS_SCHEMA

            async for chunk in stream_chat_completion(
                messages=loop_messages,
                model=effective_model,
                settings=settings,
                rag_enabled=rag_enabled,
                citations=merged_citations,
                tools=active_tools,
            ):
                if await request.is_disconnected():
                    was_aborted = True
                    break

                if chunk.model:
                    final_model = chunk.model
                if chunk.delta:
                    clean_delta, ui_patches = ui_compiler.feed(chunk.delta)
                    if clean_delta:
                        parts.append(clean_delta)
                        step_parts.append(clean_delta)
                        chunk_count += 1
                        yield _format_sse("delta", {"content": clean_delta})
                    for patch in ui_patches:
                        yield _format_sse(
                            "ui_patch",
                            {
                                "widget_id": patch.widget_id,
                                "status": patch.status,
                                "widget": patch.widget,
                                "request_id": request_id,
                            },
                        )
                if chunk.usage is not None:
                    step_usage = chunk.usage
                if chunk.tool_calls:
                    step_tool_calls.extend(chunk.tool_calls)

            if step_usage is not None:
                has_observed_usage = True
                total_prompt_tokens += step_usage.prompt_tokens
                total_completion_tokens += step_usage.completion_tokens

            if was_aborted or not step_tool_calls:
                break

            read_calls = [c for c in step_tool_calls if c.name in READ_ONLY_TOOL_NAMES]
            write_calls = [c for c in step_tool_calls if c.name in HITL_WRITE_TOOL_NAMES]

            if read_calls and step < max_steps:
                assistant_tc_payload = [
                    {
                        "id": call.id or f"call_{step}_{idx}",
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.arguments},
                    }
                    for idx, call in enumerate(read_calls)
                ]
                loop_messages.append(
                    {
                        "role": "assistant",
                        "content": "".join(step_parts) or None,
                        "tool_calls": assistant_tc_payload,
                    }
                )

                for idx, call in enumerate(read_calls):
                    call_id = call.id or f"call_{step}_{idx}"
                    yield _format_sse(
                        "tool_step",
                        {
                            "step": step,
                            "tool_call_id": call_id,
                            "tool_name": call.name,
                            "status": "running",
                            "summary": "正在调用只读工具…",
                            "request_id": request_id,
                        },
                    )
                    outcome = await execute_read_only_tool(
                        tool_name=call.name,
                        raw_arguments=call.arguments,
                        user_id=user_id,
                        settings=settings,
                    )
                    if outcome.citations:
                        for cite in outcome.citations:
                            cid = str(cite.get("chunk_id"))
                            if cid not in seen_citation_ids:
                                seen_citation_ids.add(cid)
                                merged_citations.append(cite)

                    completed_step = {
                        "step": step,
                        "tool_call_id": call_id,
                        "tool_name": call.name,
                        "status": outcome.status,
                        "duration_ms": outcome.duration_ms,
                        "summary": outcome.summary,
                    }
                    tool_steps_log.append(completed_step)
                    yield _format_sse(
                        "tool_step",
                        {
                            **completed_step,
                            "citations": outcome.citations or None,
                            "request_id": request_id,
                        },
                    )
                    loop_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": call.name,
                            "content": outcome.output_json,
                        }
                    )

                if write_calls:
                    semantic_proposal = build_tool_proposal_from_calls(
                        [(call.name, call.arguments) for call in write_calls]
                    )
                    break
                continue

            if write_calls:
                semantic_proposal = build_tool_proposal_from_calls(
                    [(call.name, call.arguments) for call in write_calls]
                )
            break

        if not was_aborted:
            tail_text, tail_patches = ui_compiler.finalize()
            if tail_text:
                parts.append(tail_text)
                chunk_count += 1
                yield _format_sse("delta", {"content": tail_text})
            for patch in tail_patches:
                yield _format_sse(
                    "ui_patch",
                    {
                        "widget_id": patch.widget_id,
                        "status": patch.status,
                        "widget": patch.widget,
                        "request_id": request_id,
                    },
                )
    except asyncio.CancelledError:
        was_aborted = True
        raise
    except LLMError as exc:
        stream_error = str(exc)
        yield _format_sse("error", {"detail": stream_error, "request_id": request_id})
    finally:
        full_content = "".join(parts).strip()
        assistant_message_id: uuid.UUID | None = None
        final_usage: LLMUsage | None = (
            LLMUsage(
                prompt_tokens=total_prompt_tokens,
                completion_tokens=total_completion_tokens,
                total_tokens=total_prompt_tokens + total_completion_tokens,
            )
            if has_observed_usage
            else None
        )
        compiled_widgets = ui_compiler.widgets
        if (full_content or compiled_widgets) and semantic_proposal is None:
            if final_usage is None:
                prompt_tokens = estimate_messages_tokens(loop_messages)
                completion_tokens = estimate_tokens(full_content)
                final_usage = LLMUsage(
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=prompt_tokens + completion_tokens,
                )
            try:
                # Shield persistence from cancellation so aborted partial replies & usage are still saved.
                assistant_message_id = await asyncio.shield(
                    _persist_assistant_result(
                        user_id=user_id,
                        conversation_id=conversation_id,
                        content=full_content,
                        model=final_model,
                        provider=provider,
                        rag_enabled=rag_enabled,
                        aborted=was_aborted,
                        usage=final_usage,
                        citations=merged_citations,
                        tool_steps=tool_steps_log or None,
                        context_budget=context_budget,
                        ui_widgets=compiled_widgets or None,
                    )
                )
            except Exception:
                assistant_message_id = None
                persist_error = "回复已生成但保存失败，刷新后可能丢失，请稍后重试。"
                record_step("chat.persist.failed", statement="assistant reply persistence raised")

    if not was_aborted and stream_error is None and persist_error is not None:
        # Generation succeeded but persistence failed: surface an error instead of a
        # normal `done`, so the client never reports a reply that cannot be reloaded.
        yield _format_sse(
            "error",
            {
                "detail": persist_error,
                "request_id": request_id,
                "persist_failed": True,
            },
        )
        return

    if not was_aborted and stream_error is None and semantic_proposal is not None:
        interrupt_payload, interrupt_msg_id = await _persist_hitl_interrupt(
            tool_proposal=semantic_proposal,
            user_id=user_id,
            conversation_id=conversation_id,
            user_message_id=user_message_id,
            user_prompt=user_prompt,
            effective_model=final_model,
            provider=provider,
            rag_enabled=rag_enabled,
        )
        yield _format_sse(
            "interrupt",
            {
                **interrupt_payload,
                "message_id": interrupt_msg_id,
                "summary": semantic_proposal.summary_text,
                "request_id": request_id,
            },
        )
        usage_payload = (
            {
                "prompt_tokens": final_usage.prompt_tokens,
                "completion_tokens": final_usage.completion_tokens,
                "total_tokens": final_usage.total_tokens,
            }
            if final_usage is not None
            else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        )
        yield _format_sse(
            "done",
            {
                "message_id": interrupt_msg_id,
                "conversation_id": str(conversation_id),
                "conversation_title": conversation_title,
                "model": final_model,
                "provider": provider,
                "interrupted": True,
                "usage": usage_payload,
                "chunk_count": chunk_count,
                "tool_steps": tool_steps_log or None,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "request_id": request_id,
            },
        )
        return

    if not was_aborted and stream_error is None:
        if provider != "mock" and full_content and assistant_message_id is not None:
            schedule_memory_consolidation(
                user_id=user_id,
                conversation_id=conversation_id,
                user_prompt=user_prompt,
                assistant_reply=full_content,
                model=final_model,
                settings=settings,
            )
            if context_budget and context_budget.get("needs_compaction"):
                schedule_context_compaction(
                    conversation_id=conversation_id,
                    compacted_up_to_message_id=assistant_message_id,
                    prompt_messages=prompt_messages,
                    assistant_reply=full_content,
                    model=final_model,
                    settings=settings,
                )
        usage_payload = (
            {
                "prompt_tokens": final_usage.prompt_tokens,
                "completion_tokens": final_usage.completion_tokens,
                "total_tokens": final_usage.total_tokens,
            }
            if final_usage is not None
            else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        )
        yield _format_sse(
            "done",
            {
                "message_id": str(assistant_message_id) if assistant_message_id else None,
                "conversation_id": str(conversation_id),
                "conversation_title": conversation_title,
                "model": final_model,
                "provider": provider,
                "usage": usage_payload,
                "chunk_count": chunk_count,
                "tool_steps": tool_steps_log or None,
                "citations": merged_citations,
                "ui_widgets": ui_compiler.widgets or None,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "request_id": request_id,
            },
        )


@router.get("", response_model=ConversationListResponse, response_model_exclude_none=True)
async def list_conversations(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """List conversations owned by the authenticated user ordered by latest update."""
    stmt = (
        select(
            Conversation,
            func.count(Message.id).label("message_count"),
        )
        .outerjoin(Message, Message.conversation_id == Conversation.id)
        .where(Conversation.user_id == current_user.id)
        .group_by(Conversation.id)
        .order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())
    )
    rows = (await session.execute(stmt)).all()
    conversations = [
        ConversationRead(
            id=conv.id,
            title=conv.title,
            model=conv.model,
            created_at=conv.created_at,
            updated_at=conv.updated_at,
            message_count=int(message_count),
        )
        for conv, message_count in rows
    ]
    record_step("conversation.listed")
    return {"conversations": conversations, **trace_payload()}


@router.post(
    "",
    status_code=201,
    response_model=ConversationResponse,
    response_model_exclude_none=True,
)
async def create_conversation(
    payload: ConversationCreate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a new persistent conversation owned by the authenticated user."""
    settings = get_settings()
    title = (payload.title or "").strip() or "新对话"
    model = (payload.model or "").strip() or settings.llm_model

    conversation = Conversation(
        user_id=current_user.id,
        title=title,
        model=model,
    )
    try:
        session.add(conversation)
        await session.flush()
        await session.commit()
        await session.refresh(conversation)
    except (SQLAlchemyError, OSError):
        await _safe_rollback(session)
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("conversation.created")
    return {
        "conversation": ConversationRead(
            id=conversation.id,
            title=conversation.title,
            model=conversation.model,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            message_count=0,
        ),
        **trace_payload(),
    }


@router.delete(
    "/{conversation_id}",
    response_model=ConversationDeleteResponse,
    response_model_exclude_none=True,
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a conversation owned by the authenticated user (messages cascade, usage logs preserved)."""
    conversation = await _get_owned_conversation(session, conversation_id, current_user.id)

    try:
        await session.delete(conversation)
        await session.commit()
    except (SQLAlchemyError, OSError):
        await _safe_rollback(session)
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("conversation.deleted")
    return {"ok": True, "conversation_id": conversation_id, **trace_payload()}


@router.get(
    "/{conversation_id}/messages",
    response_model=MessageListResponse,
    response_model_exclude_none=True,
)
async def list_messages(
    conversation_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Return ordered messages for a conversation owned by the authenticated user."""
    conversation = await _get_owned_conversation(session, conversation_id, current_user.id)

    msg_stmt = (
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.asc(), Message.id.asc())
    )
    raw_messages = (await session.execute(msg_stmt)).scalars().all()
    messages = [
        item
        for item in raw_messages
        if not is_compaction_anchor_message(item.role, item.metadata_json)
    ]
    record_step("messages.listed")
    return {
        "conversation": ConversationRead(
            id=conversation.id,
            title=conversation.title,
            model=conversation.model,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            message_count=len(messages),
        ),
        "messages": [MessageRead.model_validate(item) for item in messages],
        **trace_payload(),
    }


@router.post("/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: uuid.UUID,
    payload: ChatStreamRequest,
    request: Request,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Phase-1 short DB transaction -> release session -> stream SSE -> Phase-2 persist."""
    trimmed = payload.content.strip()
    if not trimmed:
        raise HTTPException(status_code=422, detail="消息内容不能为空。")

    settings = get_settings()
    if settings.llm_max_input_chars > 0 and len(trimmed) > settings.llm_max_input_chars:
        raise HTTPException(
            status_code=422,
            detail=f"单条消息不能超过 {settings.llm_max_input_chars} 个字符。",
        )

    conversation = await _get_owned_conversation(session, conversation_id, current_user.id)
    await enforce_llm_quota(request, str(current_user.id))
    effective_model = (payload.model or "").strip() or conversation.model or settings.llm_model
    provider = resolve_provider(settings)

    if conversation.title in DEFAULT_CONVERSATION_TITLES:
        conversation.title = _derive_title(trimmed)
    conversation.model = effective_model
    conversation.updated_at = datetime.now(timezone.utc)

    user_message = Message(
        conversation_id=conversation.id,
        role="user",
        content=trimmed,
        metadata_json={"rag_enabled": payload.rag_enabled},
    )
    try:
        session.add(user_message)
        await session.flush()
        await session.commit()
    except (SQLAlchemyError, OSError):
        await _safe_rollback(session)
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    trace = current_trace.get()
    request_id = trace.request_id if trace is not None else uuid.uuid4().hex[:12]
    conversation_title = conversation.title
    user_message_id = user_message.id

    tool_proposal = detect_hitl_tool_proposal(trimmed)
    if tool_proposal is not None:
        return await _handle_hitl_interrupt(
            session=session,
            tool_proposal=tool_proposal,
            user_id=current_user.id,
            conversation_id=conversation.id,
            conversation_title=conversation_title,
            user_message_id=user_message_id,
            user_prompt=trimmed,
            effective_model=effective_model,
            provider=provider,
            rag_enabled=payload.rag_enabled,
            request_id=request_id,
        )

    prompt_messages, citations, memories_payload, context_budget = await _assemble_prompt_context(
        session=session,
        user_id=current_user.id,
        conversation_id=conversation.id,
        query=trimmed,
        rag_enabled=payload.rag_enabled,
        settings=settings,
    )

    # Release the request-scoped DB session before holding the HTTP stream open.
    await session.close()

    return _sse_response(
        _stream_and_persist_reply(
            request=request,
            request_id=request_id,
            user_id=current_user.id,
            conversation_id=conversation_id,
            conversation_title=conversation_title,
            user_message_id=user_message_id,
            user_prompt=trimmed,
            effective_model=effective_model,
            provider=provider,
            rag_enabled=payload.rag_enabled,
            prompt_messages=prompt_messages,
            citations=citations,
            memories_payload=memories_payload,
            context_budget=context_budget,
            settings=settings,
        )
    )
