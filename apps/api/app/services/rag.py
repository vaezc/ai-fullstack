import hashlib
import html
import math
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Document, DocumentChunk

EmbeddingProviderKind = Literal["openai-compatible", "local-hash"]
RetrievalMode = Literal["hybrid", "vector", "lexical"]

_WORD_RE = re.compile(r"[a-z0-9_]+")
_CODE_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_./][a-z0-9]+)+")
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
    vector_score: float | None = None
    lexical_score: float | None = None
    vector_rank: int | None = None
    lexical_rank: int | None = None
    retrieval_mode: str = "hybrid"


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


def tokenize_for_lexical(text: str) -> list[str]:
    """Extract mixed English/code identifiers and CJK bigrams/unigrams for BM25 lexical search."""
    lowered = text.lower()
    tokens: list[str] = []

    # Preserve exact compound identifiers such as TK-20261218-A3F9, ERR-VPN-403, PP-StructureV3.
    code_tokens = _CODE_TOKEN_RE.findall(lowered)
    tokens.extend(code_tokens)

    words = _WORD_RE.findall(lowered)
    tokens.extend(words)

    cjk_chars = _CJK_RE.findall(lowered)
    tokens.extend(cjk_chars)
    for idx in range(len(cjk_chars) - 1):
        tokens.append(f"{cjk_chars[idx]}{cjk_chars[idx + 1]}")

    return tokens


def score_lexical_bm25(
    query: str,
    candidates: list[RetrievedChunk],
    *,
    k1: float = 1.2,
    b: float = 0.75,
) -> list[RetrievedChunk]:
    """Score candidate chunks using BM25 over mixed alphanumeric/code + CJK n-gram tokens."""
    query_tokens = tokenize_for_lexical(query)
    if not query_tokens or not candidates:
        return []

    query_codes = set(_CODE_TOKEN_RE.findall(query.lower()))
    doc_token_lists = [tokenize_for_lexical(f"{item.filename} {item.content}") for item in candidates]
    doc_freqs: Counter[str] = Counter()
    doc_term_counts: list[Counter[str]] = []

    for tokens in doc_token_lists:
        counts = Counter(tokens)
        doc_term_counts.append(counts)
        for token in counts:
            doc_freqs[token] += 1

    total_docs = len(candidates)
    avg_dl = sum(len(tokens) for tokens in doc_token_lists) / max(1, total_docs)
    unique_query_tokens = list(dict.fromkeys(query_tokens))

    scored: list[tuple[float, RetrievedChunk]] = []
    for item, counts, tokens in zip(candidates, doc_term_counts, doc_token_lists, strict=True):
        dl = len(tokens) or 1
        raw_score = 0.0
        for token in unique_query_tokens:
            tf = counts.get(token, 0)
            if tf == 0:
                continue
            df = doc_freqs.get(token, 0)
            idf = math.log(1.0 + (total_docs - df + 0.5) / (df + 0.5))
            denom = tf + k1 * (1.0 - b + b * (dl / max(1.0, avg_dl)))
            weight = 2.5 if token in query_codes else (1.5 if len(token) >= 2 else 0.7)
            raw_score += weight * idf * ((tf * (k1 + 1.0)) / denom)

        if raw_score > 0.0:
            scored.append((raw_score, item))

    if not scored:
        return []

    scored.sort(key=lambda pair: (-pair[0], pair[1].chunk_index))
    max_score = scored[0][0] or 1.0
    ranked: list[RetrievedChunk] = []
    for rank, (raw_score, item) in enumerate(scored, start=1):
        norm_score = round(min(1.0, raw_score / max_score), 4)
        ranked.append(
            RetrievedChunk(
                chunk_id=item.chunk_id,
                document_id=item.document_id,
                filename=item.filename,
                chunk_index=item.chunk_index,
                content=item.content,
                score=norm_score,
                page_number=item.page_number,
                block_type=item.block_type,
                bbox=item.bbox,
                vector_score=item.vector_score,
                lexical_score=norm_score,
                vector_rank=item.vector_rank,
                lexical_rank=rank,
                retrieval_mode="lexical",
            )
        )
    return ranked


def fuse_rrf(
    vector_hits: list[RetrievedChunk],
    lexical_hits: list[RetrievedChunk],
    *,
    rrf_k: int = 60,
    vector_weight: float = 1.0,
    lexical_weight: float = 1.0,
    top_k: int = 3,
    min_score: float = 0.0,
) -> list[RetrievedChunk]:
    """Merge semantic vector hits and BM25 lexical hits via Reciprocal Rank Fusion (RRF)."""
    if not vector_hits and not lexical_hits:
        return []

    safe_k = max(1, rrf_k)
    max_possible = (vector_weight + lexical_weight) / (safe_k + 1)
    merged: dict[uuid.UUID, dict[str, object]] = {}

    for rank, item in enumerate(vector_hits, start=1):
        entry = merged.setdefault(
            item.chunk_id,
            {
                "item": item,
                "rrf": 0.0,
                "vector_score": item.score,
                "lexical_score": None,
                "vector_rank": rank,
                "lexical_rank": None,
            },
        )
        entry["rrf"] = float(entry["rrf"]) + (vector_weight / (safe_k + rank))
        entry["vector_score"] = item.score
        entry["vector_rank"] = rank

    for rank, item in enumerate(lexical_hits, start=1):
        entry = merged.setdefault(
            item.chunk_id,
            {
                "item": item,
                "rrf": 0.0,
                "vector_score": None,
                "lexical_score": item.score,
                "vector_rank": None,
                "lexical_rank": rank,
            },
        )
        entry["rrf"] = float(entry["rrf"]) + (lexical_weight / (safe_k + rank))
        entry["lexical_score"] = item.score
        entry["lexical_rank"] = rank

    fused: list[RetrievedChunk] = []
    for entry in merged.values():
        item = entry["item"]
        assert isinstance(item, RetrievedChunk)
        normalized_rrf = round(min(1.0, float(entry["rrf"]) / max_possible), 4)
        if normalized_rrf < min_score:
            continue
        fused.append(
            RetrievedChunk(
                chunk_id=item.chunk_id,
                document_id=item.document_id,
                filename=item.filename,
                chunk_index=item.chunk_index,
                content=item.content,
                score=normalized_rrf,
                page_number=item.page_number,
                block_type=item.block_type,
                bbox=item.bbox,
                vector_score=entry["vector_score"],  # type: ignore[arg-type]
                lexical_score=entry["lexical_score"],  # type: ignore[arg-type]
                vector_rank=entry["vector_rank"],  # type: ignore[arg-type]
                lexical_rank=entry["lexical_rank"],  # type: ignore[arg-type]
                retrieval_mode="hybrid",
            )
        )

    fused.sort(
        key=lambda c: (
            -c.score,
            -(c.lexical_score or 0.0),
            -(c.vector_score or 0.0),
            c.chunk_index,
        )
    )
    return fused[:top_k]


async def rerank_chunks(
    query: str,
    chunks: list[RetrievedChunk],
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> list[RetrievedChunk]:
    """Optionally rerank fused candidates via an external Cohere/Jina/OpenAI-compatible /rerank endpoint."""
    api_base = settings.rag_rerank_api_base.strip()
    model = settings.rag_rerank_model.strip()
    if not api_base or not model or len(chunks) <= 1:
        return chunks

    endpoint = f"{api_base.rstrip('/')}/rerank"
    headers = {"Content-Type": "application/json"}
    if settings.rag_rerank_api_key.strip():
        headers["Authorization"] = f"Bearer {settings.rag_rerank_api_key.strip()}"

    payload = {
        "model": model,
        "query": query,
        "documents": [item.content for item in chunks],
        "top_n": len(chunks),
    }

    owns_client = http_client is None
    is_local_host = urlparse(endpoint).hostname in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(10.0, connect=5.0),
        trust_env=not is_local_host,
    )
    try:
        response = await client.post(endpoint, headers=headers, json=payload)
        if response.status_code >= 400:
            return chunks
        data = response.json()
        rows = data.get("results")
        if not isinstance(rows, list):
            return chunks
        reranked: list[RetrievedChunk] = []
        seen_indices: set[int] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            idx = row.get("index")
            rel = row.get("relevance_score")
            if not isinstance(idx, int) or idx < 0 or idx >= len(chunks) or idx in seen_indices:
                continue
            seen_indices.add(idx)
            item = chunks[idx]
            reranked.append(
                RetrievedChunk(
                    chunk_id=item.chunk_id,
                    document_id=item.document_id,
                    filename=item.filename,
                    chunk_index=item.chunk_index,
                    content=item.content,
                    score=round(float(rel), 4) if isinstance(rel, (int, float)) else item.score,
                    page_number=item.page_number,
                    block_type=item.block_type,
                    bbox=item.bbox,
                    vector_score=item.vector_score,
                    lexical_score=item.lexical_score,
                    vector_rank=item.vector_rank,
                    lexical_rank=item.lexical_rank,
                    retrieval_mode=f"{item.retrieval_mode}+rerank",
                )
            )
        return reranked or chunks
    except (httpx.HTTPError, ValueError):
        return chunks
    finally:
        if owns_client:
            await client.aclose()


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
    """Generate embeddings via OpenAI-compatible /embeddings or local deterministic hash."""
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


async def _vector_search_chunks(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    query_vector: list[float],
    limit: int,
) -> list[RetrievedChunk]:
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
    for rank, row in enumerate(rows, start=1):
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
                vector_score=score,
                vector_rank=rank,
                retrieval_mode="vector",
            )
        )
    return results


async def _lexical_search_chunks(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    limit: int,
    max_scan: int = 300,
) -> list[RetrievedChunk]:
    stmt = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            Document.filename,
            DocumentChunk.chunk_index,
            DocumentChunk.content,
            DocumentChunk.metadata_json,
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            Document.user_id == user_id,
            Document.status == "ready",
        )
        .order_by(Document.created_at.desc(), DocumentChunk.chunk_index.asc())
        .limit(max_scan)
    )
    rows = (await session.execute(stmt)).all()
    candidates = [
        RetrievedChunk(
            chunk_id=row.id,
            document_id=row.document_id,
            filename=row.filename,
            chunk_index=int(row.chunk_index),
            content=row.content,
            score=0.0,
            page_number=(row.metadata_json or {}).get("page_number"),
            block_type=(row.metadata_json or {}).get("block_type"),
            bbox=(row.metadata_json or {}).get("bbox"),
            retrieval_mode="lexical",
        )
        for row in rows
    ]
    return score_lexical_bm25(query, candidates)[:limit]


async def search_user_chunks(
    *,
    session: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    settings: Settings,
    top_k: int | None = None,
    mode: RetrievalMode | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[list[RetrievedChunk], EmbeddingProviderKind]:
    """Run hybrid (pgvector + BM25 RRF), vector-only, or lexical-only Top-K search scoped to user_id."""
    trimmed = query.strip()
    effective_mode: RetrievalMode = mode or settings.rag_retrieval_mode
    provider = resolve_embedding_provider(settings)
    if not trimmed:
        return [], provider

    limit = top_k or settings.rag_top_k
    candidate_k = max(limit * 4, 12)

    vector_hits: list[RetrievedChunk] = []
    if effective_mode in {"hybrid", "vector"}:
        vectors, provider = await embed_texts([trimmed], settings, http_client=http_client)
        query_vector = vectors[0]
        if any(query_vector):
            vector_hits = await _vector_search_chunks(
                session=session,
                user_id=user_id,
                query_vector=query_vector,
                limit=candidate_k if effective_mode == "hybrid" else limit,
            )

    if effective_mode == "vector":
        filtered = [c for c in vector_hits if c.score >= settings.rag_min_score][:limit]
        return await rerank_chunks(trimmed, filtered, settings, http_client=http_client), provider

    lexical_hits = await _lexical_search_chunks(
        session=session,
        user_id=user_id,
        query=trimmed,
        limit=candidate_k if effective_mode == "hybrid" else limit,
    )

    if effective_mode == "lexical":
        filtered = [c for c in lexical_hits if c.score >= settings.rag_min_score][:limit]
        return await rerank_chunks(trimmed, filtered, settings, http_client=http_client), provider

    fused = fuse_rrf(
        vector_hits,
        lexical_hits,
        rrf_k=settings.rag_rrf_k,
        top_k=limit,
        min_score=settings.rag_min_score,
    )
    reranked = await rerank_chunks(trimmed, fused, settings, http_client=http_client)
    return reranked, provider


def build_rag_context(chunks: list[RetrievedChunk]) -> str:
    """Format retrieved chunks into a numbered citation block for the LLM system prompt."""
    sections = []
    for idx, item in enumerate(chunks, start=1):
        sections.append(
            f"[{idx}] 来源：{item.filename}"
            f"{f'（第 {item.page_number} 页）' if item.page_number else ''}\n{item.content}"
        )
    return "\n\n".join(sections)
