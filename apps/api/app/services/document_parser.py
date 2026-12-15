from pathlib import Path

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings
from app.services.rag import chunk_text


class ParserError(Exception):
    pass


class ParsedBlock(BaseModel):
    page_number: int = Field(ge=1, le=10000)
    block_type: str = Field(max_length=100)
    content: str = Field(max_length=1_000_000)
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)


class ParsedDocument(BaseModel):
    parser: str
    page_count: int = Field(ge=1)
    blocks: list[ParsedBlock]


def validate_upload(filename: str, content: bytes, max_bytes: int) -> str:
    if not content:
        raise ParserError("文件为空。")
    if len(content) > max_bytes:
        raise ParserError(f"文件大小超出上限（最大 {max_bytes // (1024 * 1024)} MB）。")
    ext = Path(filename).suffix.lower()
    signatures = {
        ".pdf": (b"%PDF-", "application/pdf"),
        ".png": (b"\x89PNG\r\n\x1a\n", "image/png"),
        ".jpg": (b"\xff\xd8\xff", "image/jpeg"),
        ".jpeg": (b"\xff\xd8\xff", "image/jpeg"),
    }
    if ext not in signatures:
        raise ParserError("仅支持 PDF、PNG、JPEG 文件。")
    signature, mime = signatures[ext]
    if not content.startswith(signature):
        raise ParserError("文件内容与扩展名不匹配，或文件已损坏。")
    return mime


def build_parsed_chunks(
    blocks: list[ParsedBlock], chunk_size: int = 500, chunk_overlap: int = 80
) -> list[ParsedBlock]:
    chunks = []
    for block in blocks:
        if not block.content.strip():
            continue
        pieces = (
            [block.content.strip()]
            if block.block_type in {"table", "formula"}
            else chunk_text(block.content, chunk_size, chunk_overlap)
        )
        chunks.extend(block.model_copy(update={"content": piece}) for piece in pieces)
    if not chunks:
        raise ParserError("未识别到可检索的文字，请检查文件清晰度。")
    return chunks


async def parse_document(path: Path, filename: str, settings: Settings) -> ParsedDocument:
    if not settings.document_parser_url.strip():
        raise ParserError("文档解析服务尚未配置，请联系管理员。")
    try:
        async with httpx.AsyncClient(timeout=settings.document_parser_timeout_seconds, trust_env=False) as client:
            with path.open("rb") as source:
                response = await client.post(
                    f"{settings.document_parser_url.rstrip('/')}/parse",
                    files={"file": (filename, source)},
                )
        if response.status_code == 422:
            raise ParserError("文件无法解析，请检查是否损坏、加密或超过页数/像素限制。")
        if response.status_code == 504:
            raise ParserError("文档解析超时，请拆分文件后重试。")
        if response.status_code >= 400:
            raise ParserError("文档解析服务暂时不可用，可以稍后重试。")
        result = ParsedDocument.model_validate(response.json())
        if result.page_count > settings.document_max_pages or any(b.page_number > result.page_count for b in result.blocks):
            raise ParserError("解析结果页码超出允许范围。")
        if sum(len(b.content) for b in result.blocks) > settings.document_max_parsed_chars:
            raise ParserError("识别内容过多，请拆分文件后重试。")
        return result
    except (httpx.HTTPError, OSError):
        raise ParserError("无法连接文档解析服务或读取文件，可以稍后重试。") from None
    except (ValueError, ValidationError):
        raise ParserError("文档解析服务返回的数据格式异常。") from None
