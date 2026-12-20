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
    effective_mode = payload.mode or settings.rag_retrieval_mode
    try:
        chunks, embedding_provider = await search_user_chunks(
            session=session,
            user_id=current_user.id,
            query=trimmed,
            settings=settings,
            top_k=payload.top_k,
            mode=effective_mode,
        )
    except RAGError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    record_step(
        "rag.hybrid_searched" if effective_mode == "hybrid" else "rag.searched",
        statement=f"mode={effective_mode} hits={len(chunks)} provider={embedding_provider}",
    )
    return {
        "query": trimmed,
        "embedding_provider": embedding_provider,
        "retrieval_mode": effective_mode,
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
                vector_score=item.vector_score,
                lexical_score=item.lexical_score,
                vector_rank=item.vector_rank,
                lexical_rank=item.lexical_rank,
                retrieval_mode=item.retrieval_mode,
            )
            for item in chunks
        ],
        **trace_payload(),
    }


ENTERPRISE_SAMPLE_DOCUMENTS: list[tuple[str, str]] = [
    (
        "企业IT服务与账号权限管理规范.md",
        """# 企业 IT 服务与账号权限管理规范（2026 版）

## 1. 远程接入与 VPN 权限
- 正式员工因出差或居家办公需要访问内网（GitLab、ERP、测试环境）时，可申请开通公司 VPN 权限。
- 申请条件：需由本人通过 IT 服务台提交工单，说明部门与业务用途；研发、运维与售后岗位默认 4 个工作小时内开通，其他岗位需直属主管审批。
- 安全红线：严禁将 VPN 账号或 MFA 令牌外借；连续 90 天未使用将自动回收权限。

## 2. 办公电脑与软件故障 SLA
- 紧急故障（无法开机、蓝屏、账号被锁导致完全无法办公）：IT 工程师 **30 分钟内响应，2 小时内提供替代方案**。
- 普通故障（外设异常、常规软件安装、打印机配置）：**4 个工作小时内响应，1 个工作日内解决**。
- 付费商业软件（如 JetBrains、Figma、Adobe 等）采购需在 IT 工单中注明项目预算归属，单价超过 2000 元/年需部门总监审批。
""",
    ),
    (
        "员工休假与差旅报销管理制度.md",
        """# 员工休假与差旅报销管理制度（2026 版）

## 1. 年假与病假规定
- 员工入职满 1 年享受法定带薪年假 5 天，司龄每满 1 年额外增加 1 天公司福利年假（上限 15 天）。
- 病假超过 2 天（含）需在 HR 服务台提交工单并附二级及以上医院开具的诊断证明；未及时提交证明将按事假核算。
- 在职证明、收入证明与社保参保记录可通过 HR 服务台在线提单，常规 **1 个工作日内**出具电子签章件。

## 2. 差旅住宿与报销标准
- 住宿报销上限（含税）：**一线城市（北上广深）650 元/晚**，新一线及省会城市 480 元/晚，其他城市 380 元/晚；超标部分需事前提交特批工单说明原因，否则由个人承担。
- 市内交通与餐饮补贴：出差期间按 120 元/天定额发放餐补，市内打车凭电子发票与行程单实报实销。
- 报销截止时间：员工须在**出差结束后的 15 个工作日内**提交报销单，跨自然季度逾期未报销需提交财务与 HR 联合特批工单。
""",
    ),
]


@router.post("/seed-samples", status_code=201)
async def seed_enterprise_samples(
    current_user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
):
    """Seed two realistic enterprise IT/HR policy documents into the user's knowledge base (idempotent)."""
    settings = get_settings()
    existing_names = set(
        (
            await session.execute(
                select(Document.filename).where(Document.user_id == current_user.id)
            )
        )
        .scalars()
        .all()
    )

    created_docs: list[DocumentRead] = []
    skipped = 0
    for filename, raw_content in ENTERPRISE_SAMPLE_DOCUMENTS:
        if filename in existing_names:
            skipped += 1
            continue
        chunks = chunk_text(
            raw_content,
            chunk_size=settings.rag_chunk_size,
            chunk_overlap=settings.rag_chunk_overlap,
        )
        try:
            vectors, embedding_provider = await embed_texts(chunks, settings)
        except RAGError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from None

        doc = Document(
            user_id=current_user.id,
            filename=filename,
            content_type="text/markdown",
            file_size=len(raw_content.encode("utf-8")),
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
                        "source": "enterprise_sample",
                    },
                )
            )
        await session.flush()
        created_docs.append(
            DocumentRead(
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
        )

    try:
        await session.commit()
    except (SQLAlchemyError, OSError):
        await session.rollback()
        raise HTTPException(status_code=503, detail="数据库暂时不可用，请稍后重试。") from None

    record_step("rag.samples_seeded", statement=f"created={len(created_docs)} skipped={skipped}")
    return {
        "created_count": len(created_docs),
        "skipped_count": skipped,
        "documents": created_docs,
        **trace_payload(),
    }
