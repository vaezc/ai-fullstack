import logging
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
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
    DocumentAcceptedResponse,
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
from app.services.document_parser import ParserError, validate_upload
from app.services.document_storage import remove_document_files, source_path, store_source

router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED_EXTENSIONS = {".md", ".markdown", ".txt", ""}


@router.post("/upload", status_code=202, response_model=DocumentAcceptedResponse,
             response_model_exclude_none=True)
async def upload_document(
    file: UploadFile,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    settings = get_settings()
    if not settings.is_document_async_upload_available:
        await file.close()
        raise HTTPException(
            status_code=503,
            detail="当前云端演示版未启用 PDF/图片 OCR 解析，请使用文本/Markdown 导入，或运行本地 Docker 完整版体验。",
        )
    filename = Path((file.filename or "").replace("\\", "/")).name.strip()
    if not filename or len(filename) > 255:
        raise HTTPException(status_code=422, detail="文件名不能为空且不能超过255字符。")
    try:
        content = await file.read(settings.document_max_file_bytes + 1)
    finally:
        await file.close()
    try:
        mime = validate_upload(filename, content, settings.document_max_file_bytes)
    except ParserError as exc:
        code = 413 if len(content) > settings.document_max_file_bytes else 422
        raise HTTPException(status_code=code, detail=str(exc)) from None
    document = Document(id=uuid.uuid4(), user_id=current_user.id, filename=filename,
                        content_type=mime, file_size=len(content), status="pending")
    try:
        store_source(current_user.id, document.id, content)
        session.add(document)
        await session.flush()
        response_document = DocumentRead.model_validate(document)
        await session.commit()
    except (SQLAlchemyError, OSError):
        await session.rollback()
        remove_document_files(current_user.id, document.id)
        raise HTTPException(status_code=503, detail="文件暂时无法保存，请稍后重试。") from None
    return {"document": response_document, **trace_payload()}


async def _owned_document(document_id, user_id, session, *, lock=False):
    stmt = select(Document).where(Document.id == document_id, Document.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update()
    document = (await session.execute(stmt)).scalar_one_or_none()
    if document is None:
        raise HTTPException(status_code=404, detail="文档不存在或无权访问。")
    return document


@router.get("/{document_id}/source")
async def read_document_source(
    document_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    document = await _owned_document(document_id, current_user.id, session)
    path = source_path(current_user.id, document_id)
    if not path.is_file() or document.content_type not in {"application/pdf", "image/png", "image/jpeg"}:
        raise HTTPException(status_code=404, detail="该文档没有可查看的原文件。")
    return FileResponse(path, media_type=document.content_type, filename=document.filename,
                        content_disposition_type="inline",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/{document_id}/retry", status_code=202,
             response_model=DocumentAcceptedResponse, response_model_exclude_none=True)
async def retry_document(
    document_id: uuid.UUID,
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    document = await _owned_document(document_id, current_user.id, session, lock=True)
    if document.status != "failed":
        raise HTTPException(status_code=409, detail="只有处理失败的文档可以重试。")
    if not source_path(current_user.id, document_id).is_file():
        raise HTTPException(status_code=404, detail="原文件已不存在，请重新上传。")
    document.status = "pending"
    document.error_message = None
    await session.commit()
    await session.refresh(document)
    return {"document": DocumentRead.model_validate(document), **trace_payload()}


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
    ).with_for_update()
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
    try:
        remove_document_files(current_user.id, document_id)
    except OSError:
        logging.getLogger(__name__).exception("Could not remove document files: %s", document_id)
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
                page_number=item.page_number,
                block_type=item.block_type,
                bbox=item.bbox,
            )
            for item in chunks
        ],
        **trace_payload(),
    }
