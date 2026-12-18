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
    HITL_TOOLS_SCHEMA,
    ToolProposal,
    build_memory_context,
    build_tool_proposal_from_calls,
    detect_hitl_tool_proposal,
    search_user_memories,
)
from app.services.llm import (
    LLMError,
    LLMUsage,
    estimate_messages_tokens,
    estimate_tokens,
    resolve_provider,
    stream_chat_completion,
)
from app.services.memory_writer import schedule_memory_consolidation
from app.services.rag import RAGError, build_citation_preview, build_rag_context, search_user_chunks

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
) -> uuid.UUID:
    """Phase-2 short DB transaction: persist assistant reply and token usage after SSE finishes."""
    async with async_session_factory() as persist_session:
        assistant_message = Message(
            conversation_id=conversation_id,
            role="assistant",
            content=content,
            metadata_json={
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
            },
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
) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Load recent history, cross-thread memories, and optional RAG chunks for the LLM prompt."""
    history_stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(desc(Message.created_at), desc(Message.id))
        .limit(settings.llm_context_messages)
    )
    recent_messages = list(reversed((await session.execute(history_stmt)).scalars().all()))

    prompt_messages: list[dict[str, str]] = [
        {"role": "system", "content": settings.llm_system_prompt}
    ]

    recalled_memories = await search_user_memories(
        session=session,
        user_id=user_id,
        query=query,
        settings=settings,
        top_k=3,
    )
    memories_payload = [
        {
            "id": str(item.id),
            "category": item.category,
            "content": item.content,
            "score": item.score,
        }
        for item in recalled_memories
    ]
    if recalled_memories:
        prompt_messages.append(
            {
                "role": "system",
                "content": (
                    "以下是该用户的跨会话长期记忆（偏好/背景），请在回答时自然遵循：\n"
                    + build_memory_context(recalled_memories)
                ),
            }
        )

    citations: list[dict[str, Any]] = []
    if rag_enabled:
        try:
            retrieved_chunks, _embedding_provider = await search_user_chunks(
                session=session,
                user_id=user_id,
                query=query,
                settings=settings,
            )
            matched_chunks = [chunk for chunk in retrieved_chunks if chunk.score > 0.0]
            if matched_chunks:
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
                    }
                    for chunk in matched_chunks
                ]
                prompt_messages.append(
                    {
                        "role": "system",
                        "content": (
                            "请优先基于以下知识库检索片段回答用户问题，并在回答中标注引用编号（如 [1]）：\n\n"
                            + build_rag_context(matched_chunks)
                        ),
                    }
                )
        except RAGError:
            citations = []

    for item in recent_messages:
        if item.role in {"user", "assistant"}:
            prompt_messages.append({"role": item.role, "content": item.content})

    return prompt_messages, citations, memories_payload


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
    prompt_messages: list[dict[str, str]],
    citations: list[dict[str, Any]],
    memories_payload: list[dict[str, Any]],
    settings: Settings,
) -> AsyncIterator[str]:
    """Stream LLM tokens over SSE with no open DB connection, then persist reply & usage."""
    started = time.perf_counter()
    parts: list[str] = []
    chunk_count = 0
    final_model = effective_model
    final_usage: LLMUsage | None = None
    semantic_proposal: ToolProposal | None = None
    was_aborted = False
    stream_error: str | None = None
    persist_error: str | None = None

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
            "citations": citations,
            "memories": memories_payload,
        },
    )

    try:
        async for chunk in stream_chat_completion(
            messages=prompt_messages,
            model=effective_model,
            settings=settings,
            rag_enabled=rag_enabled,
            citations=citations,
            tools=HITL_TOOLS_SCHEMA,
        ):
            if await request.is_disconnected():
                was_aborted = True
                break

            if chunk.model:
                final_model = chunk.model
            if chunk.delta:
                parts.append(chunk.delta)
                chunk_count += 1
                yield _format_sse("delta", {"content": chunk.delta})
            if chunk.usage is not None:
                final_usage = chunk.usage
            if chunk.tool_calls and semantic_proposal is None:
                semantic_proposal = build_tool_proposal_from_calls(
                    [(call.name, call.arguments) for call in chunk.tool_calls]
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
        if full_content and semantic_proposal is None:
            if final_usage is None:
                prompt_tokens = estimate_messages_tokens(prompt_messages)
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
                        citations=citations,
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
    messages = (await session.execute(msg_stmt)).scalars().all()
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

    prompt_messages, citations, memories_payload = await _assemble_prompt_context(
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
            settings=settings,
        )
    )
