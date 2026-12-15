"""Durable single-job worker: python -m app.document_worker (run separately from API)."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select

from app.core.config import get_settings
from app.db.session import async_session_factory, close_db
from app.models import Document, DocumentChunk
from app.services.document_parser import ParserError, build_parsed_chunks, parse_document
from app.services.document_storage import document_directory, source_path
from app.services.llm import estimate_tokens
from app.services.rag import RAGError, embed_texts

logger = logging.getLogger(__name__)


async def process_next_document() -> bool:
    settings = get_settings()
    # Lease exceeds the bounded parser and embedding requests. A crashed worker's
    # documents become claimable again; old workers cannot overwrite a new lease.
    now = datetime.now(timezone.utc)
    lease_seconds = max(900, settings.document_parser_timeout_seconds + settings.llm_timeout_seconds + 120)
    async with async_session_factory() as session:
        document = (await session.execute(
            select(Document).where(
                Document.content_type.in_(["application/pdf", "image/png", "image/jpeg"]),
                or_(Document.status == "pending", and_(Document.status == "processing",
                    Document.updated_at < now - timedelta(seconds=lease_seconds))),
            ).order_by(Document.created_at).with_for_update(skip_locked=True).limit(1)
        )).scalar_one_or_none()
        if document is None:
            return False
        document.status = "processing"
        document.updated_at = now
        document.error_message = None
        document_id, user_id, filename = document.id, document.user_id, document.filename
        await session.commit()

    error = None
    chunks = []
    vectors = []
    provider = ""
    result = None
    try:
        result = await parse_document(source_path(user_id, document_id), filename, settings)
        chunks = build_parsed_chunks(result.blocks, settings.rag_chunk_size, settings.rag_chunk_overlap)
        # Bound each embedding request, and the entire job, to preserve the lease.
        async with asyncio.timeout(settings.llm_timeout_seconds):
            vectors, provider = await embed_texts([c.content for c in chunks], settings)
    except (ParserError, RAGError) as exc:
        error = str(exc)
    except Exception:
        logger.exception("Document processing failed: %s", document_id)
        error = "文档处理暂时失败，请稍后重试。"

    async with async_session_factory() as session:
        document = (await session.execute(select(Document).where(
            Document.id == document_id, Document.user_id == user_id,
            Document.status == "processing", Document.updated_at == now,
        ).with_for_update())).scalar_one_or_none()
        if document is None:
            return True  # Deleted or claimed by another worker; never recreate it.
        if error is None:
            try:
                (document_directory(user_id, document_id) / "parsed.json").write_text(
                    json.dumps(result.model_dump(), ensure_ascii=False), encoding="utf-8")
            except OSError:
                error = "无法保存文档解析结果，请稍后重试。"
        if error:
            document.status = "failed"
            document.error_message = error
        else:
            for index, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
                session.add(DocumentChunk(document_id=document_id, chunk_index=index,
                    content=chunk.content, token_count=estimate_tokens(chunk.content), embedding=vector,
                    metadata_json={"filename": filename, "embedding_provider": provider,
                        "parser": result.parser, "page_number": chunk.page_number,
                        "block_type": chunk.block_type, "bbox": chunk.bbox}))
            document.status = "ready"
        await session.commit()
    return True


async def main():
    logging.basicConfig(level=logging.INFO)
    try:
        while True:
            try:
                if await process_next_document():
                    continue
            except Exception:
                logger.exception("Worker iteration failed")
            await asyncio.sleep(3)
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
