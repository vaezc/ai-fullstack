"""Progressive document slicing service (inspired by Gemini API File Slicing).

Allows ReAct agents and MCP clients to inspect large parsed documents in two stages:
  1. `mode="outline"` — lightweight page-by-page block inventory + short previews.
  2. `mode="full"` — bounded page range (`start_page..end_page`, capped at MAX_SLICE_PAGES)
     with optional `block_types` filtering (e.g., `["table", "formula"]`).

Tracks `full_document_tokens`, `returned_tokens`, and `token_savings_pct` so callers
and offline evals can measure exact context-window savings vs. full-document stuffing.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, DocumentChunk
from app.services.document_parser import ParsedBlock, ParsedDocument
from app.services.document_storage import document_directory
from app.services.llm import estimate_tokens

MAX_SLICE_PAGES = 5
OUTLINE_PREVIEW_CHARS = 60
SUPPORTED_CONTENT_LAYERS = frozenset({"page_text", "page_image"})


def read_parsed_document_page_count(user_id: uuid.UUID, document_id: uuid.UUID) -> int | None:
    """Best-effort page_count lookup from local parsed.json for MCP resource metadata."""
    parsed_file = document_directory(user_id, document_id) / "parsed.json"
    if not parsed_file.is_file():
        return None
    try:
        raw = json.loads(parsed_file.read_text(encoding="utf-8"))
        page_count = raw.get("page_count")
        return int(page_count) if isinstance(page_count, int) and page_count >= 1 else None
    except (OSError, ValueError, TypeError):
        return None


def slice_parsed_document(
    parsed: ParsedDocument,
    *,
    document_id: str,
    filename: str,
    start_page: int | None = None,
    end_page: int | None = None,
    block_types: list[str] | None = None,
    mode: str = "full",
    content_layers: list[str] | None = None,
) -> dict[str, Any]:
    """Slice a ParsedDocument into an outline or bounded page window with token metrics."""
    normalized_mode = mode.strip().lower() if mode else "full"
    if normalized_mode not in {"outline", "full"}:
        normalized_mode = "full"

    requested_layers = [
        layer.strip().lower()
        for layer in (content_layers or ["page_text"])
        if isinstance(layer, str) and layer.strip()
    ] or ["page_text"]
    degraded_layers = [layer for layer in requested_layers if layer == "page_image"]
    active_layers = [layer for layer in requested_layers if layer == "page_text"] or ["page_text"]

    allowed_types = {
        bt.strip().lower()
        for bt in (block_types or [])
        if isinstance(bt, str) and bt.strip()
    }

    full_text = "\n".join(b.content for b in parsed.blocks if b.content.strip())
    full_document_tokens = estimate_tokens(full_text)
    total_pages = parsed.page_count

    if normalized_mode == "outline":
        pages_by_num: dict[int, list[ParsedBlock]] = {}
        for block in parsed.blocks:
            pages_by_num.setdefault(block.page_number, []).append(block)

        outline_pages: list[dict[str, Any]] = []
        for page_num in range(1, total_pages + 1):
            blocks = pages_by_num.get(page_num, [])
            if allowed_types:
                blocks = [b for b in blocks if b.block_type.lower() in allowed_types]
                if not blocks:
                    continue
            counts = Counter(b.block_type for b in blocks)
            joined = " ".join(" ".join(b.content.split()) for b in blocks if b.content.strip())
            preview = (
                joined[:OUTLINE_PREVIEW_CHARS] + "…"
                if len(joined) > OUTLINE_PREVIEW_CHARS
                else joined
            )
            outline_pages.append(
                {
                    "page_number": page_num,
                    "block_counts": dict(counts),
                    "preview": preview,
                }
            )

        returned_tokens = estimate_tokens(json.dumps(outline_pages, ensure_ascii=False))
        savings_pct = (
            round(max(0.0, (1.0 - returned_tokens / full_document_tokens) * 100.0), 1)
            if full_document_tokens > 0
            else 0.0
        )
        return {
            "document_id": document_id,
            "filename": filename,
            "parser": parsed.parser,
            "mode": "outline",
            "total_pages": total_pages,
            "active_content_layers": active_layers,
            "degraded_content_layers": degraded_layers,
            "pages": outline_pages,
            "full_document_tokens": full_document_tokens,
            "returned_tokens": returned_tokens,
            "token_savings_pct": savings_pct,
            "next_step_hint": "使用 inspect_document_slice(mode='full', start_page=..., end_page=...) 精读目标页。",
        }

    # Bounded full-page slicing (1-indexed inclusive, capped to MAX_SLICE_PAGES)
    effective_start = max(1, int(start_page or 1))
    if effective_start > total_pages:
        return {
            "document_id": document_id,
            "filename": filename,
            "parser": parsed.parser,
            "mode": "full",
            "total_pages": total_pages,
            "requested_range": [effective_start, int(end_page or effective_start)],
            "returned_range": [],
            "truncated_by_page_limit": False,
            "active_content_layers": active_layers,
            "degraded_content_layers": degraded_layers,
            "pages": [],
            "full_document_tokens": full_document_tokens,
            "returned_tokens": 0,
            "token_savings_pct": 100.0 if full_document_tokens > 0 else 0.0,
        }

    requested_end = int(end_page) if end_page is not None else min(total_pages, effective_start + 1)
    requested_end = max(effective_start, min(total_pages, requested_end))
    capped_end = min(requested_end, effective_start + MAX_SLICE_PAGES - 1)
    truncated_by_page_limit = capped_end < requested_end

    pages_payload: list[dict[str, Any]] = []
    for page_num in range(effective_start, capped_end + 1):
        page_blocks = [
            b
            for b in parsed.blocks
            if b.page_number == page_num
            and (not allowed_types or b.block_type.lower() in allowed_types)
        ]
        pages_payload.append(
            {
                "page_number": page_num,
                "blocks": [
                    {
                        "block_type": b.block_type,
                        "content": b.content,
                        **({"bbox": b.bbox} if b.bbox else {}),
                    }
                    for b in page_blocks
                ],
            }
        )

    returned_text = "\n".join(
        blk["content"] for page in pages_payload for blk in page["blocks"] if blk["content"].strip()
    )
    returned_tokens = estimate_tokens(returned_text)
    savings_pct = (
        round(max(0.0, (1.0 - returned_tokens / full_document_tokens) * 100.0), 1)
        if full_document_tokens > 0
        else 0.0
    )

    result: dict[str, Any] = {
        "document_id": document_id,
        "filename": filename,
        "parser": parsed.parser,
        "mode": "full",
        "total_pages": total_pages,
        "returned_range": [effective_start, capped_end],
        "truncated_by_page_limit": truncated_by_page_limit,
        "active_content_layers": active_layers,
        "degraded_content_layers": degraded_layers,
        "pages": pages_payload,
        "full_document_tokens": full_document_tokens,
        "returned_tokens": returned_tokens,
        "token_savings_pct": savings_pct,
    }
    if degraded_layers:
        result["layer_note"] = (
            "当前后端仅启用本地 parsed.json 文本/版面层（page_text）；"
            "page_image 视觉层将在接入多模态视觉模型后按相同页码范围透传。"
        )
    return result


async def load_and_slice_document(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    document_id: str,
    start_page: int | None = None,
    end_page: int | None = None,
    block_types: list[str] | None = None,
    mode: str = "full",
    content_layers: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Verify tenant ownership, load parsed.json (or chunk fallback), and return the slice."""
    try:
        doc_uuid = uuid.UUID(document_id.strip())
    except (ValueError, AttributeError):
        return None, "invalid_document_id"

    doc = (
        await session.execute(
            select(Document).where(Document.id == doc_uuid, Document.user_id == user_id)
        )
    ).scalar_one_or_none()
    if doc is None:
        return None, "document_not_found"

    parsed_file = document_directory(user_id, doc.id) / "parsed.json"
    parsed: ParsedDocument | None = None
    if parsed_file.is_file():
        try:
            parsed = ParsedDocument.model_validate(json.loads(parsed_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            parsed = None

    if parsed is None:
        # Fallback for plain-text / Markdown documents without parsed.json: synthesize pages from chunks.
        chunk_rows = (
            (
                await session.execute(
                    select(DocumentChunk)
                    .where(DocumentChunk.document_id == doc.id)
                    .order_by(DocumentChunk.chunk_index.asc())
                )
            )
            .scalars()
            .all()
        )
        if not chunk_rows:
            return None, "document_has_no_parsed_content"

        blocks: list[ParsedBlock] = []
        max_page = 1
        for idx, chunk in enumerate(chunk_rows):
            meta = chunk.metadata_json if isinstance(chunk.metadata_json, dict) else {}
            raw_page = meta.get("page_number")
            page_num = int(raw_page) if isinstance(raw_page, int) and raw_page >= 1 else (idx // 4) + 1
            max_page = max(max_page, page_num)
            blocks.append(
                ParsedBlock(
                    page_number=page_num,
                    block_type=str(meta.get("block_type") or "text"),
                    content=chunk.content,
                )
            )
        parsed = ParsedDocument(parser="chunk_fallback", page_count=max_page, blocks=blocks)

    sliced = slice_parsed_document(
        parsed,
        document_id=str(doc.id),
        filename=doc.filename,
        start_page=start_page,
        end_page=end_page,
        block_types=block_types,
        mode=mode,
        content_layers=content_layers,
    )
    return sliced, None
