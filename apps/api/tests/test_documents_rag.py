import json
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.config import Settings, get_settings
from app.db.redis import get_redis
from app.db.session import async_session_factory
from app.main import app
from app.models import User
from app.services.rag import chunk_text, embed_texts


def _new_user_payload() -> dict[str, str]:
    return {
        "email": f"rag-{uuid.uuid4().hex}@example.com",
        "display_name": "RAG测试",
        "password": "Day5-password-99!",
    }


async def _cleanup_user(email: str) -> None:
    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.email == email.lower()))
        await session.commit()


async def _cleanup_rate_limit_keys(*keys: str) -> None:
    if not keys:
        return
    try:
        client = get_redis()
        await client.delete(*keys)
    except Exception:
        pass


def _parse_sse_events(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_chunk_text_splits_long_content_with_overlap() -> None:
    long_text = ("FastAPI 与 pgvector 向量检索实战。" * 30) + "\n\n" + ("Redis 限流与缓存设计。" * 25)
    chunks = chunk_text(long_text, chunk_size=180, chunk_overlap=30)
    assert len(chunks) >= 3
    assert all(len(chunk) <= 180 for chunk in chunks)


async def test_openai_compatible_embeddings_client_parses_vectors() -> None:
    vec_a = [0.1] * 768
    vec_b = [0.2] * 768

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://localhost:11434/v1/embeddings")
        assert "authorization" not in request.headers
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "embeddinggemma-2"
        assert body["input"] == ["first", "second"]
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": vec_b},
                    {"index": 0, "embedding": vec_a},
                ]
            },
        )

    # Local Ollama keyless mode (EMBEDDING_API_BASE without EMBEDDING_API_KEY)
    settings = Settings(
        embedding_api_base="http://localhost:11434/v1",
        embedding_api_key="",
        embedding_model="embeddinggemma-2",
        embedding_dim=768,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        vectors, provider = await embed_texts(["first", "second"], settings, http_client=client)

    assert provider == "openai-compatible"
    assert vectors == [vec_a, vec_b]

    # Chat-only key (e.g. DeepSeek) without EMBEDDING_API_BASE/KEY falls back cleanly to local-hash
    chat_only_settings = Settings(
        llm_api_base="https://api.deepseek.com/v1",
        llm_api_key="sk-deepseek-chat-only",
        embedding_api_base="",
        embedding_api_key="",
        embedding_dim=768,
    )
    fallback_vectors, fallback_provider = await embed_texts(["hello"], chat_only_settings)
    assert fallback_provider == "local-hash"
    assert len(fallback_vectors[0]) == 768


async def test_documents_ingest_pgvector_search_rag_chat_and_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_a = _new_user_payload()
    user_b = _new_user_payload()
    user_a_id: str | None = None
    user_b_id: str | None = None

    base_settings = get_settings()
    local_settings = Settings(
        app_env=base_settings.app_env,
        database_url=base_settings.database_url,
        redis_url=base_settings.redis_url,
        jwt_secret=base_settings.jwt_secret,
        llm_api_key="",
        llm_model="gpt-4o-mini",
        embedding_api_base="",
        embedding_api_key="",
    )
    monkeypatch.setattr("app.routers.documents.get_settings", lambda: local_settings)
    monkeypatch.setattr("app.routers.chat.get_settings", lambda: local_settings)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            reg_a = await client.post("/users", json=user_a)
            assert reg_a.status_code == 201
            user_a_id = reg_a.json()["user"]["id"]
            login_a = await client.post(
                "/auth/login",
                json={"email": user_a["email"], "password": user_a["password"]},
                headers={"X-Forwarded-For": "198.51.100.51"},
            )
            headers_a = {"Authorization": f"Bearer {login_a.json()['access_token']}"}

            reg_b = await client.post("/users", json=user_b)
            assert reg_b.status_code == 201
            user_b_id = reg_b.json()["user"]["id"]
            login_b = await client.post(
                "/auth/login",
                json={"email": user_b["email"], "password": user_b["password"]},
                headers={"X-Forwarded-For": "198.51.100.52"},
            )
            headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}

            # Reject unsupported binary extension
            bad_doc = await client.post(
                "/documents",
                json={"filename": "malware.exe", "content": "not allowed"},
                headers=headers_a,
            )
            assert bad_doc.status_code == 422

            # Ingest 2 distinct knowledge documents for User A
            doc1 = await client.post(
                "/documents",
                json={
                    "filename": "pgvector-guide.md",
                    "content": (
                        "PostgreSQL pgvector 使用 HNSW 索引和 vector_cosine_ops 算子类"
                        "来加速 1536 维向量的余弦相似度检索。"
                    ),
                    "content_type": "text/markdown",
                },
                headers=headers_a,
            )
            assert doc1.status_code == 201
            doc1_data = doc1.json()
            assert doc1_data["document"]["status"] == "ready"
            assert doc1_data["document"]["chunk_count"] >= 1
            assert doc1_data["embedding_provider"] == "local-hash"
            doc1_id = doc1_data["document"]["id"]

            doc2 = await client.post(
                "/documents",
                json={
                    "filename": "redis-rate-limit.md",
                    "content": "Redis 使用原子 Lua 脚本实现固定窗口限流，超限返回 HTTP 429 和 Retry-After。",
                    "content_type": "text/markdown",
                },
                headers=headers_a,
            )
            assert doc2.status_code == 201

            # List documents
            listed = await client.get("/documents", headers=headers_a)
            assert listed.status_code == 200
            assert len(listed.json()["documents"]) == 2

            # pgvector cosine similarity search ranks pgvector-guide.md #1
            search_a = await client.post(
                "/documents/search",
                json={"query": "pgvector HNSW 余弦相似度检索", "top_k": 2},
                headers=headers_a,
            )
            assert search_a.status_code == 200
            results_a = search_a.json()["results"]
            assert len(results_a) >= 1
            assert results_a[0]["filename"] == "pgvector-guide.md"
            assert results_a[0]["score"] > 0

            # User B cannot see or delete User A's documents
            search_b = await client.post(
                "/documents/search",
                json={"query": "pgvector HNSW 余弦相似度检索", "top_k": 3},
                headers=headers_b,
            )
            assert search_b.status_code == 200
            assert search_b.json()["results"] == []

            forbidden_del = await client.delete(f"/documents/{doc1_id}", headers=headers_b)
            assert forbidden_del.status_code == 404

            # Chat stream with rag_enabled=True injects citations into meta & persisted message
            conv = await client.post("/conversations", json={}, headers=headers_a)
            conv_id = conv.json()["conversation"]["id"]

            stream_res = await client.post(
                f"/conversations/{conv_id}/messages/stream",
                json={"content": "pgvector HNSW 余弦索引怎么工作的？", "rag_enabled": True},
                headers=headers_a,
            )
            assert stream_res.status_code == 200
            events = _parse_sse_events(stream_res.text)
            meta_payload = events[0][1]
            assert len(meta_payload["citations"]) >= 1
            assert meta_payload["citations"][0]["filename"] == "pgvector-guide.md"

            streamed_text = "".join(
                data["content"] for name, data in events if name == "delta"
            )
            assert "pgvector-guide.md" in streamed_text

            msgs = await client.get(f"/conversations/{conv_id}/messages", headers=headers_a)
            assistant_msg = msgs.json()["messages"][1]
            assert assistant_msg["metadata_json"]["citations"][0]["filename"] == "pgvector-guide.md"

            # Deleting document cascades chunks
            deleted = await client.delete(f"/documents/{doc1_id}", headers=headers_a)
            assert deleted.status_code == 200
            after_delete = await client.post(
                "/documents/search",
                json={"query": "pgvector HNSW 余弦相似度检索", "top_k": 3},
                headers=headers_a,
            )
            assert all(
                item["filename"] != "pgvector-guide.md"
                for item in after_delete.json()["results"]
            )
    finally:
        await _cleanup_user(user_a["email"])
        await _cleanup_user(user_b["email"])
        keys = [
            "rate_limit:auth_login:198.51.100.51",
            "rate_limit:auth_login:198.51.100.52",
        ]
        if user_a_id:
            keys.append(f"rate_limit:api_usage:{user_a_id}")
        if user_b_id:
            keys.append(f"rate_limit:api_usage:{user_b_id}")
        await _cleanup_rate_limit_keys(*keys)
