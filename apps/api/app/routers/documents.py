import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import require_authenticated_user
from app.core.observability import record_step, trace_payload
from app.db.session import get_db
from app.models import Document, DocumentChunk, User
from app.schemas.document import (
    DocumentCreate,
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentRead,
    DocumentResponse,
    DocumentSearchRequest,
    DocumentSearchResponse,
    RetrievedChunkRead,
)
from app.services.llm import estimate_tokens
from app.services.rag import RAGError, chunk_text, embed_texts, search_user_chunks

router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED_EXTENSIONS = {".md", ".markdown", ".txt", ""}


def _validate_filename(raw_name: str) -> str:
    cleaned = Path(raw_name.strip()).name
    if not cleaned:
        raise HTTPException(status_code=422, detail="文件名不能为空。")
    ext = Path(cleaned).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail="目前仅支持 .md / .markdown / .txt 纯文本文档。",
        )
    return cleaned


@router.get("", response_model=DocumentListResponse, response_model_exclude_none=True)
async def list_documents(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """List knowledge documents owned by the authenticated user."""
    stmt = (
        select(
            Document,
            func.count(DocumentChunk.id).label("chunk_count"),
        )
        .outerjoin(DocumentChunk, DocumentChunk.document_id == Document.id)
        .where(Document.user_id == current_user.id)
        .group_by(Document.id)
        .order_by(Document.created_at.desc())
    )
    rows = (await session.execute(stmt)).all()
    documents = [
        DocumentRead(
            id=doc.id,
            filename=doc.filename,
            content_type=doc.content_type,
            file_size=doc.file_size,
            status=doc.status,
            error_message=doc.error_message,
            chunk_count=int(chunk_count),
            created_at=doc.created_at,
            updated_at=doc.updated_at,
        )
        for doc, chunk_count in rows
    ]
    record_step("document.listed")
    return {"documents": documents, **trace_payload()}


@router.post(
    "",
    status_code=201,
    response_model=DocumentResponse,
    response_model_exclude_none=True,
)
async def ingest_document(
    payload: DocumentCreate,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Chunk, embed, and persist a text/markdown document into pgvector."""
    settings = get_settings()
    filename = _validate_filename(payload.filename)
    raw_bytes = payload.content.encode("utf-8")
    if len(raw_bytes) > settings.rag_max_file_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"文档大小超出上限（最大 {settings.rag_max_file_bytes // (1024 * 1024)} MB）。",
        )

    chunks = chunk_text(
        payload.content,
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
    )
    if not chunks:
        raise HTTPException(status_code=422, detail="文档内容为空，无法切片入库。")

    try:
        vectors, embedding_provider = await embed_texts(chunks, settings)
    except RAGError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    document = Document(
        user_id=current_user.id,
        filename=filename,
        content_type=payload.content_type.strip() or "text/markdown",
        file_size=len(raw_bytes),
        status="ready",
    )

    try:
        session.add(document)
        await session.flush()

        for idx, (chunk_content, vector) in enumerate(zip(chunks, vectors, strict=True)):
            session.add(
                DocumentChunk(
                    document_id=document.id,
                    chunk_index=idx,
                    content=chunk_content,
                    token_count=estimate_tokens(chunk_content),
                    embedding=vector,
                    metadata_json={
                        "filename": filename,
                        "embedding_provider": embedding_provider,
                    },
                )
            )

        await session.commit()
        await session.refresh(document)
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step(
        "document.ingested",
        statement=f"chunks={len(chunks)} provider={embedding_provider}",
    )
    return {
        "document": DocumentRead(
            id=document.id,
            filename=document.filename,
            content_type=document.content_type,
            file_size=document.file_size,
            status=document.status,
            error_message=document.error_message,
            chunk_count=len(chunks),
            created_at=document.created_at,
            updated_at=document.updated_at,
        ),
        "embedding_provider": embedding_provider,
        **trace_payload(),
    }


@router.delete(
    "/{document_id}",
    response_model=DocumentDeleteResponse,
    response_model_exclude_none=True,
)
async def delete_document(
    document_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a knowledge document and cascade-delete all of its chunks."""
    stmt = select(Document).where(
        Document.id == document_id,
        Document.user_id == current_user.id,
    )
    document = (await session.execute(stmt)).scalar_one_or_none()
    if document is None:
        raise HTTPException(status_code=404, detail="文档不存在或无权访问。")

    try:
        await session.delete(document)
        await session.commit()
    except (SQLAlchemyError, OSError):
        try:
            await session.rollback()
        except (SQLAlchemyError, OSError):
            pass
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("document.deleted")
    return {"ok": True, "document_id": document_id, **trace_payload()}


@router.post(
    "/search",
    response_model=DocumentSearchResponse,
    response_model_exclude_none=True,
)
async def search_documents(
    payload: DocumentSearchRequest,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Search the authenticated user's knowledge chunks via pgvector cosine similarity."""
    trimmed = payload.query.strip()
    if not trimmed:
        raise HTTPException(status_code=422, detail="检索问题不能为空。")

    settings = get_settings()
    try:
        chunks, embedding_provider = await search_user_chunks(
            session=session,
            user_id=current_user.id,
            query=trimmed,
            settings=settings,
            top_k=payload.top_k,
        )
    except RAGError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    record_step(
        "rag.searched",
        statement=f"hits={len(chunks)} provider={embedding_provider}",
    )
    return {
        "query": trimmed,
        "embedding_provider": embedding_provider,
        "results": [
            RetrievedChunkRead(
                chunk_id=item.chunk_id,
                document_id=item.document_id,
                filename=item.filename,
                chunk_index=item.chunk_index,
                content=item.content,
                score=item.score,
            )
            for item in chunks
        ],
        **trace_payload(),
    }
