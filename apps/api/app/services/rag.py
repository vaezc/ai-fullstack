import hashlib
import html
import math
import re
import uuid
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Document, DocumentChunk

EmbeddingProviderKind = Literal["openai-compatible", "local-hash"]

_WORD_RE = re.compile(r"[a-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    chunk_index: int
    content: str
    score: float
    page_number: int | None = None
    block_type: str | None = None
    bbox: list[float] | None = None


class RAGError(Exception):
    """Raised when document embedding or retrieval fails."""


def build_citation_preview(chunk: RetrievedChunk, max_chars: int = 140) -> str:
    content = chunk.content
    if chunk.block_type == "table":
        content = html.unescape(re.sub(r"<[^>]+>", " ", content))
        content = " ".join(content.split())
    return content[:max_chars]


def resolve_embedding_provider(settings: Settings) -> EmbeddingProviderKind:
    """Use OpenAI-compatible embeddings when EMBEDDING_API_BASE (e.g. Ollama) or EMBEDDING_API_KEY is set."""
    if settings.embedding_api_base.strip() or settings.embedding_api_key.strip():
        return "openai-compatible"
    return "local-hash"


def chunk_text(text: str, chunk_size: int = 500, chunk_overlap: int = 80) -> list[str]:
    """Split text into paragraph-aware overlapping chunks."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    safe_size = max(50, chunk_size)
    safe_overlap = max(0, min(chunk_overlap, safe_size // 2))
    step = max(1, safe_size - safe_overlap)

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", normalized) if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush_current() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for paragraph in paragraphs:
        if len(paragraph) > safe_size:
            flush_current()
            start = 0
            while start < len(paragraph):
                piece = paragraph[start : start + safe_size].strip()
                if piece:
                    chunks.append(piece)
                if start + safe_size >= len(paragraph):
                    break
                start += step
            continue

        if not current:
            current = paragraph
        elif len(current) + 2 + len(paragraph) <= safe_size:
            current = f"{current}\n\n{paragraph}"
        else:
            flush_current()
            if safe_overlap > 0 and chunks:
                tail = chunks[-1][-safe_overlap:].strip()
                candidate = f"{tail}\n\n{paragraph}" if tail else paragraph
                current = candidate if len(candidate) <= safe_size else paragraph
            else:
                current = paragraph

    flush_current()
    return chunks


def _extract_features(text: str) -> list[str]:
    lowered = text.lower()
    features: list[str] = []

    words = _WORD_RE.findall(lowered)
    features.extend(words)
    for idx in range(len(words) - 1):
        features.append(f"{words[idx]}_{words[idx + 1]}")

    cjk_chars = _CJK_RE.findall(lowered)
    features.extend(cjk_chars)
    for idx in range(len(cjk_chars) - 1):
        features.append(f"{cjk_chars[idx]}{cjk_chars[idx + 1]}")

    return features


def embed_text_local_hash(text: str, dim: int = 768) -> list[float]:
    """Deterministic L2-normalized feature-hashing embedding for offline/zero-key pgvector search."""
    vector = [0.0] * dim
    features = _extract_features(text)
    if not features:
        return vector

    for token in features:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        bucket = value % dim
        sign = 1.0 if (value >> 63) == 0 else -1.0
        vector[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return vector
    return [v / norm for v in vector]


async def embed_texts(
    texts: list[str],
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[list[list[float]], EmbeddingProviderKind]:
    """Generate 1536-dim embeddings via OpenAI-compatible /embeddings or local deterministic hash."""
    if not texts:
        return [], resolve_embedding_provider(settings)

    provider = resolve_embedding_provider(settings)
    if provider == "local-hash":
        return [embed_text_local_hash(item, settings.embedding_dim) for item in texts], provider

    api_base = settings.embedding_api_base.strip() or settings.llm_api_base.strip()
    endpoint = f"{api_base.rstrip('/')}/embeddings"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if settings.embedding_api_key.strip():
        headers["Authorization"] = f"Bearer {settings.embedding_api_key.strip()}"
    payload = {
        "model": settings.embedding_model,
        "input": texts,
    }

    owns_client = http_client is None
    is_local_host = urlparse(endpoint).hostname in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10.0),
        trust_env=not is_local_host,
    )

    try:
        response = await client.post(endpoint, headers=headers, json=payload)
        if response.status_code >= 400:
            raise RAGError(f"上游 Embedding 接口返回错误（HTTP {response.status_code}）。")
        data = response.json()
        items = data.get("data")
        if not isinstance(items, list) or len(items) != len(texts):
            raise RAGError("上游 Embedding 响应格式异常。")
        items_sorted = sorted(items, key=lambda row: int(row.get("index", 0)))
        vectors = [list(map(float, row["embedding"])) for row in items_sorted]
        for vec in vectors:
            if len(vec) != settings.embedding_dim:
                raise RAGError(
                    f"向量维度不匹配：期望 {settings.embedding_dim}，实际 {len(vec)}。"
                )
        return vectors, provider
    except RAGError:
        raise
    except httpx.TimeoutException:
        raise RAGError("请求上游 Embedding 服务超时，请稍后重试。") from None
    except httpx.HTTPError as exc:
        raise RAGError(f"连接上游 Embedding 服务失败（{exc.__class__.__name__}）。") from None
    finally:
        if owns_client:
            await client.aclose()


async def search_user_chunks(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    settings: Settings,
    top_k: int | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[list[RetrievedChunk], EmbeddingProviderKind]:
    """Run pgvector cosine-distance Top-K search scoped strictly to the user's ready documents."""
    trimmed = query.strip()
    if not trimmed:
        return [], resolve_embedding_provider(settings)

    vectors, provider = await embed_texts([trimmed], settings, http_client=http_client)
    query_vector = vectors[0]
    if not any(query_vector):
        return [], provider

    limit = top_k or settings.rag_top_k
    distance_expr = DocumentChunk.embedding.cosine_distance(query_vector)
    stmt = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            Document.filename,
            DocumentChunk.chunk_index,
            DocumentChunk.content,
            DocumentChunk.metadata_json,
            distance_expr.label("distance"),
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            Document.user_id == user_id,
            Document.status == "ready",
            DocumentChunk.embedding.is_not(None),
        )
        .order_by(distance_expr.asc(), DocumentChunk.chunk_index.asc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    results: list[RetrievedChunk] = []
    for row in rows:
        distance = float(row.distance) if row.distance is not None else 1.0
        score = round(max(0.0, 1.0 - distance), 4)
        results.append(
            RetrievedChunk(
                chunk_id=row.id,
                document_id=row.document_id,
                filename=row.filename,
                chunk_index=int(row.chunk_index),
                content=row.content,
                score=score,
                page_number=(row.metadata_json or {}).get("page_number"),
                block_type=(row.metadata_json or {}).get("block_type"),
                bbox=(row.metadata_json or {}).get("bbox"),
            )
        )
    return results, provider


def build_rag_context(chunks: list[RetrievedChunk]) -> str:
    """Format retrieved chunks into a numbered citation block for the LLM system prompt."""
    sections = []
    for idx, item in enumerate(chunks, start=1):
        sections.append(
            f"[{idx}] 来源：{item.filename}"
            f"{f'（第 {item.page_number} 页）' if item.page_number else ''}\n{item.content}"
        )
    return "\n\n".join(sections)
