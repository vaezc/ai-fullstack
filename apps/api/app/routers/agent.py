import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import require_authenticated_user
from app.core.observability import record_step, trace_payload
from app.db.session import get_db
from app.models import AgentRun, Conversation, Document, DocumentChunk, Message, ServiceTicket, User, UserMemory
from app.routers.tickets import build_timeline_event, generate_ticket_no, serialize_tickets
from app.schemas.agent import (
    AgentResumeRequest,
    AgentResumeResponse,
    AgentRunListResponse,
    AgentRunRead,
    MemoryCreate,
    MemoryDeleteResponse,
    MemoryListResponse,
    MemoryRead,
    MemoryResponse,
)
from app.schemas.chat import MessageRead
from app.schemas.document import DocumentRead
from app.schemas.ticket import ServiceTicketRead
from app.services.agent import TICKET_CATEGORY_LABELS, TICKET_PRIORITY_LABELS
from app.services.llm import estimate_tokens
from app.services.rag import RAGError, chunk_text, embed_texts

memories_router = APIRouter(prefix="/memories", tags=["memories"])
agent_router = APIRouter(prefix="/agent", tags=["agent"])


@memories_router.get("", response_model=MemoryListResponse, response_model_exclude_none=True)
async def list_memories(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """List cross-thread long-term memories owned by the authenticated user."""
    stmt = (
        select(UserMemory)
        .where(UserMemory.user_id == current_user.id)
        .order_by(UserMemory.created_at.desc())
    )
    items = (await session.execute(stmt)).scalars().all()
    record_step("memory.listed")
    return {
        "memories": [MemoryRead.model_validate(item) for item in items],
        **trace_payload(),
    }


@memories_router.post(
    "",
    status_code=201,
    response_model=MemoryResponse,
    response_model_exclude_none=True,
)
async def create_memory(
    payload: MemoryCreate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Embed and persist a cross-thread long-term user memory."""
    trimmed = payload.content.strip()
    if not trimmed:
        raise HTTPException(status_code=422, detail="记忆内容不能为空。")

    settings = get_settings()
    try:
        vectors, embedding_provider = await embed_texts([trimmed], settings)
    except RAGError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    memory = UserMemory(
        user_id=current_user.id,
        category=payload.category,
        content=trimmed,
        embedding=vectors[0],
        metadata_json={"embedding_provider": embedding_provider, "source": "manual"},
    )
    try:
        session.add(memory)
        await session.flush()
        await session.commit()
        await session.refresh(memory)
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("memory.created", statement=f"category={payload.category} provider={embedding_provider}")
    return {
        "memory": MemoryRead.model_validate(memory),
        "embedding_provider": embedding_provider,
        **trace_payload(),
    }


@memories_router.delete(
    "/{memory_id}",
    response_model=MemoryDeleteResponse,
    response_model_exclude_none=True,
)
async def delete_memory(
    memory_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a long-term memory owned by the authenticated user."""
    stmt = select(UserMemory).where(
        UserMemory.id == memory_id,
        UserMemory.user_id == current_user.id,
    )
    memory = (await session.execute(stmt)).scalar_one_or_none()
    if memory is None:
        raise HTTPException(status_code=404, detail="长期记忆不存在或无权访问。")

    try:
        await session.delete(memory)
        await session.commit()
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("memory.deleted")
    return {"ok": True, "memory_id": memory_id, **trace_payload()}


@agent_router.get("/runs", response_model=AgentRunListResponse, response_model_exclude_none=True)
async def list_agent_runs(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    conversation_id: uuid.UUID | None = Query(default=None),
):
    """List durable agent run checkpoints owned by the authenticated user."""
    stmt = select(AgentRun).where(AgentRun.user_id == current_user.id)
    if conversation_id is not None:
        stmt = stmt.where(AgentRun.conversation_id == conversation_id)
    stmt = stmt.order_by(AgentRun.created_at.desc()).limit(30)
    runs = (await session.execute(stmt)).scalars().all()
    record_step("agent.runs.listed")
    return {
        "runs": [AgentRunRead.model_validate(item) for item in runs],
        **trace_payload(),
    }


@agent_router.post(
    "/runs/{run_id}/resume",
    response_model=AgentResumeResponse,
    response_model_exclude_none=True,
)
async def resume_agent_run(
    run_id: uuid.UUID,
    payload: AgentResumeRequest,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Resume a paused HITL agent checkpoint with human approval or rejection."""
    # Lock the run row so concurrent approvals serialize: the second request blocks until
    # the first commits, then observes the terminal status and returns 409 instead of
    # duplicating the memory/document write.
    stmt = (
        select(AgentRun)
        .where(
            AgentRun.id == run_id,
            AgentRun.user_id == current_user.id,
        )
        .with_for_update()
    )
    run = (await session.execute(stmt)).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="审批任务不存在或无权访问。")

    if run.status != "waiting_approval":
        raise HTTPException(
            status_code=409,
            detail=f"该审批任务已处理（当前状态：{run.status}），无法重复提交。",
        )

    settings = get_settings()
    tool_name = run.pending_tool_name or ""
    tool_args = dict(run.pending_tool_args or {})
    if payload.edited_content is not None and payload.edited_content.strip():
        tool_args["content"] = payload.edited_content.strip()

    created_memory: MemoryRead | None = None
    created_document: DocumentRead | None = None
    created_ticket: ServiceTicketRead | None = None

    if payload.decision == "rejected":
        run.status = "rejected"
        run.decision = "rejected"
        run.result_summary = f"用户已拒绝执行工具 {tool_name}，未修改任何持久化数据。"
        reply_content = f"已收到你的决定：取消执行 `{tool_name}`，未对长期记忆或知识库做任何写入。"
    else:
        if tool_name == "save_user_memory":
            memory_content = str(tool_args.get("content") or "").strip()
            category = str(tool_args.get("category") or "preference")
            if category not in {"preference", "fact", "project", "instruction"}:
                category = "preference"
            if not memory_content:
                raise HTTPException(status_code=422, detail="待写入的记忆内容为空。")

            try:
                vectors, embedding_provider = await embed_texts([memory_content], settings)
            except RAGError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from None

            memory = UserMemory(
                user_id=current_user.id,
                source_conversation_id=run.conversation_id,
                category=category,
                content=memory_content,
                embedding=vectors[0],
                metadata_json={
                    "embedding_provider": embedding_provider,
                    "source": "agent_hitl",
                    "run_id": str(run.id),
                },
            )
            session.add(memory)
            await session.flush()
            created_memory = MemoryRead.model_validate(memory)
            run.status = "completed"
            run.decision = "approved"
            run.pending_tool_args = tool_args
            run.result_summary = f"已写入长期记忆：「{memory_content[:120]}」"
            reply_content = (
                f"已批准并从断点恢复执行：这条信息已写入你的跨会话长期记忆（`user_memories`）：\n"
                f"「{memory_content}」\n后续新建任何对话都会自动召回它。"
            )
        elif tool_name == "save_knowledge_note":
            filename = str(tool_args.get("filename") or "agent-note.md").strip()
            note_content = str(tool_args.get("content") or "").strip()
            chunks = chunk_text(
                note_content,
                chunk_size=settings.rag_chunk_size,
                chunk_overlap=settings.rag_chunk_overlap,
            )
            if not chunks:
                raise HTTPException(status_code=422, detail="待写入的知识笔记内容为空。")

            try:
                vectors, embedding_provider = await embed_texts(chunks, settings)
            except RAGError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from None

            doc = Document(
                user_id=current_user.id,
                filename=filename,
                content_type="text/markdown",
                file_size=len(note_content.encode("utf-8")),
                status="ready",
            )
            session.add(doc)
            await session.flush()
            for idx, (chunk_str, vec) in enumerate(zip(chunks, vectors, strict=True)):
                session.add(
                    DocumentChunk(
                        document_id=doc.id,
                        chunk_index=idx,
                        content=chunk_str,
                        token_count=estimate_tokens(chunk_str),
                        embedding=vec,
                        metadata_json={
                            "filename": filename,
                            "embedding_provider": embedding_provider,
                            "run_id": str(run.id),
                        },
                    )
                )
            await session.flush()
            created_document = DocumentRead(
                id=doc.id,
                filename=doc.filename,
                content_type=doc.content_type,
                file_size=doc.file_size,
                status=doc.status,
                error_message=doc.error_message,
                chunk_count=len(chunks),
                created_at=doc.created_at,
                updated_at=doc.updated_at,
            )
            run.status = "completed"
            run.decision = "approved"
            run.pending_tool_args = tool_args
            run.result_summary = f"已写入知识库文档 {filename}（{len(chunks)} 个切片）"
            reply_content = (
                f"已批准并从断点恢复执行：笔记已切片（{len(chunks)} 块）并写入 `pgvector` 知识库 `{filename}`。"
            )
        elif tool_name == "create_service_ticket":
            category = str(tool_args.get("category") or "it_support")
            if category not in {"it_support", "hr_service", "admin_request"}:
                category = "it_support"
            priority = str(tool_args.get("priority") or "normal")
            if priority not in {"low", "normal", "high", "urgent"}:
                priority = "normal"
            title = str(tool_args.get("title") or "").strip()[:200]
            description = str(tool_args.get("description") or tool_args.get("content") or "").strip()[:4000]
            if not title or not description:
                raise HTTPException(status_code=422, detail="工单标题或详细说明不能为空。")

            now = datetime.now(timezone.utc)
            ticket = ServiceTicket(
                ticket_no=generate_ticket_no(now),
                user_id=current_user.id,
                conversation_id=run.conversation_id,
                agent_run_id=run.id,
                category=category,
                priority=priority,
                title=title,
                description=description,
                status="pending_approval",
                metadata_json={
                    "source": "agent_hitl",
                    "run_id": str(run.id),
                    "timeline": [
                        build_timeline_event(
                            "submitted",
                            current_user,
                            note="通过 AI 助手草拟并经本人复核提交，进入审批队列",
                            at=now,
                        )
                    ],
                },
            )
            session.add(ticket)
            await session.flush()
            created_ticket = (
                await serialize_tickets(session, [ticket], {current_user.id: current_user})
            )[0]
            cat_label = TICKET_CATEGORY_LABELS.get(category, category)
            pri_label = TICKET_PRIORITY_LABELS.get(priority, priority)
            run.status = "completed"
            run.decision = "approved"
            run.pending_tool_args = tool_args
            run.result_summary = f"已提交工单 {ticket.ticket_no}（{cat_label}，待审批）：{title}"
            reply_content = (
                f"工单草稿已确认并正式提交至审批队列：\n"
                f"- **工单编号**：`{ticket.ticket_no}`\n"
                f"- **工单类型**：{cat_label}（优先级：{pri_label}）\n"
                f"- **工单标题**：{title}\n"
                f"- **当前状态**：待审批（将由审批人/服务台审核处理）\n\n"
                f"你可以在左侧「工单」台账中随时跟踪审批进度。"
            )
        else:
            raise HTTPException(status_code=400, detail=f"不支持的工具类型：{tool_name}")

    result_message = Message(
        conversation_id=run.conversation_id,
        role="assistant",
        content=reply_content,
        metadata_json={
            "agent_resume": {
                "run_id": str(run.id),
                "tool_name": tool_name,
                "decision": payload.decision,
                "status": run.status,
            }
        },
    )
    session.add(result_message)
    await session.execute(
        update(Conversation)
        .where(Conversation.id == run.conversation_id)
        .values(updated_at=datetime.now(timezone.utc))
    )

    # Reconcile the originating interrupt message with the terminal run state so that
    # reloading history no longer re-renders a "waiting_approval" card after a decision.
    interrupt_messages = (
        await session.execute(
            select(Message).where(
                Message.conversation_id == run.conversation_id,
                Message.metadata_json["interrupt"]["run_id"].astext == str(run.id),
            )
        )
    ).scalars().all()
    for interrupt_message in interrupt_messages:
        metadata = dict(interrupt_message.metadata_json or {})
        interrupt_meta = dict(metadata.get("interrupt") or {})
        interrupt_meta["status"] = run.status
        interrupt_meta["decision"] = payload.decision
        metadata["interrupt"] = interrupt_meta
        interrupt_message.metadata_json = metadata

    try:
        await session.commit()
        await session.refresh(run)
        await session.refresh(result_message)
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("agent.run.resumed", statement=f"tool={tool_name} decision={payload.decision}")
    return {
        "run": AgentRunRead.model_validate(run),
        "message": MessageRead.model_validate(result_message),
        "created_memory": created_memory,
        "created_document": created_document,
        "created_ticket": created_ticket,
        **trace_payload(),
    }
