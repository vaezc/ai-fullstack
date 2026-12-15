import pytest
import uuid
from datetime import datetime, timedelta, timezone

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.db.session import async_session_factory
from app.main import app
from app.models import Document, DocumentChunk, User
from app.document_worker import process_next_document
from app.services.document_parser import ParsedDocument
from app.services.document_storage import source_path
from app.services.rag import RetrievedChunk, build_citation_preview, build_rag_context

from app.services.document_parser import ParserError, ParsedBlock, build_parsed_chunks, validate_upload


def test_upload_checks_signature_extension_and_size():
    assert validate_upload("scan.pdf", b"%PDF-1.4\n", 100) == "application/pdf"
    assert validate_upload("photo.JPG", b"\xff\xd8\xfftest", 100) == "image/jpeg"
    for name, content in [("x.exe", b"%PDF-1.4"), ("x.pdf", b"hello"), ("x.png", b""), ("../", b"x")]:
        with pytest.raises(ParserError):
            validate_upload(name, content, 100)
    with pytest.raises(ParserError, match="大小"):
        validate_upload("x.pdf", b"%PDF-" + b"0" * 100, 100)


def test_parsed_chunks_keep_tables_whole_and_pages_separate():
    table = "<table>" + "<tr><td>武汉</td><td>350 元</td></tr>" * 30 + "</table>"
    blocks = [
        ParsedBlock(page_number=1, block_type="text", content="差旅制度。" * 50, bbox=[0, 0, 100, 100]),
        ParsedBlock(page_number=2, block_type="table", content=table, bbox=[1, 2, 300, 400]),
    ]
    chunks = build_parsed_chunks(blocks, chunk_size=100, chunk_overlap=20)
    assert len(chunks) > 2
    assert chunks[-1].content == table
    assert chunks[-1].page_number == 2
    assert chunks[-1].bbox == [1, 2, 300, 400]
    assert all(c.page_number == 1 for c in chunks[:-1])


def test_empty_recognition_is_explicit_failure():
    with pytest.raises(ParserError, match="识别"):
        build_parsed_chunks([ParsedBlock(page_number=1, block_type="text", content="  ")])


def test_table_citation_preview_is_readable_without_exposing_markup():
    chunk = RetrievedChunk(chunk_id=uuid.uuid4(), document_id=uuid.uuid4(), filename="table.pdf",
        chunk_index=0, score=1, block_type="table", content="<table><tr><td>武汉</td><td>350元&amp;发票</td></tr></table>")
    assert build_citation_preview(chunk) == "武汉 350元&发票"
    assert "<table>" in chunk.content  # Model/retrieval keeps the original structure.


def test_model_context_cites_page_without_debug_metadata():
    chunk = RetrievedChunk(chunk_id=uuid.uuid4(), document_id=uuid.uuid4(), filename="table.pdf",
        chunk_index=2, score=0.07, page_number=1, content="上海住宿500元")
    context = build_rag_context([chunk])
    assert context == "[1] 来源：table.pdf（第 1 页）\n上海住宿500元"
    assert "相似度" not in context


async def test_durable_upload_retry_citations_isolation_and_delete(monkeypatch, tmp_path):
    settings = get_settings().model_copy(update={"document_storage_dir": str(tmp_path),
        "embedding_api_base": "", "embedding_api_key": "", "llm_api_key": ""})
    for module in ("app.routers.documents", "app.routers.chat", "app.services.document_storage", "app.document_worker"):
        monkeypatch.setattr(f"{module}.get_settings", lambda: settings)
    email = f"parser-{uuid.uuid4().hex}@example.com"
    email_b = f"parser-{uuid.uuid4().hex}@example.com"
    response = ParsedDocument(parser="test-fixture", page_count=2, blocks=[
        ParsedBlock(page_number=2, block_type="table", content="武汉住宿每晚350元", bbox=[0.1, 0.2, 0.8, 0.9])])

    async def success(*args):
        return response

    async def failure(*args):
        raise ParserError("测试解析失败")

    monkeypatch.setattr("app.document_worker.parse_document", failure)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            a = await client.post("/users", json={"email": email, "display_name": "解析测试", "password": "Parser-test-42!"})
            assert a.status_code == 201
            user_id = uuid.UUID(a.json()["user"]["id"])
            login = await client.post("/auth/login", json={"email": email, "password": "Parser-test-42!"},
                                      headers={"X-Forwarded-For": "198.51.100.211"})
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            b = await client.post("/users", json={"email": email_b, "display_name": "隔离测试", "password": "Parser-test-42!"})
            assert b.status_code == 201
            login_b = await client.post("/auth/login", json={"email": email_b, "password": "Parser-test-42!"},
                                        headers={"X-Forwarded-For": "198.51.100.212"})
            headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}
            invalid = await client.post("/documents/upload", files={"file": ("bad.pdf", b"fake")}, headers=headers)
            assert invalid.status_code == 422
            settings.document_max_file_bytes = 20
            oversized = await client.post("/documents/upload", files={"file": ("big.pdf", b"%PDF-" + b"x" * 20)}, headers=headers)
            assert oversized.status_code == 413
            settings.document_max_file_bytes = 20 * 1024 * 1024
            upload = await client.post("/documents/upload", files={"file": ("scan.pdf", b"%PDF-1.4 test")}, headers=headers)
            assert upload.status_code == 202
            doc = upload.json()["document"]
            doc_id = doc["id"]
            assert doc["status"] == "pending"
            assert source_path(user_id, uuid.UUID(doc_id)).exists()
            assert (await client.get(f"/documents/{doc_id}/source", headers=headers)).content == b"%PDF-1.4 test"
            for url, method in ((f"/documents/{doc_id}/source", "get"), (f"/documents/{doc_id}/retry", "post"), (f"/documents/{doc_id}", "delete")):
                assert (await getattr(client, method)(url, headers=headers_b)).status_code == 404
            assert await process_next_document()
            listed = (await client.get("/documents", headers=headers)).json()["documents"]
            assert listed[0]["status"] == "failed"
            assert listed[0]["error_message"] == "测试解析失败"
            assert listed[0]["chunk_count"] == 0
            assert (await client.post(f"/documents/{doc_id}/retry", headers=headers)).status_code == 202
            assert (await client.post(f"/documents/{doc_id}/retry", headers=headers)).status_code == 409
            # Reclaim a task left behind by a crashed worker.
            async with async_session_factory() as session:
                row = await session.get(Document, uuid.UUID(doc_id))
                row.status = "processing"
                row.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
                await session.commit()
            monkeypatch.setattr("app.document_worker.parse_document", success)
            assert await process_next_document()
            hit = (await client.post("/documents/search", json={"query": "武汉住宿350元"}, headers=headers)).json()["results"][0]
            assert hit["page_number"] == 2
            assert hit["block_type"] == "table"
            assert hit["bbox"] == [0.1, 0.2, 0.8, 0.9]
            conv = (await client.post("/conversations", json={}, headers=headers)).json()["conversation"]["id"]
            stream = await client.post(f"/conversations/{conv}/messages/stream", json={"content": "武汉住宿350元", "rag_enabled": True}, headers=headers)
            assert '"page_number": 2' in stream.text
            history = (await client.get(f"/conversations/{conv}/messages", headers=headers)).json()
            assert history["messages"][1]["metadata_json"]["citations"][0]["page_number"] == 2
            assert (await client.delete(f"/documents/{doc_id}", headers=headers)).status_code == 200
            assert not source_path(user_id, uuid.UUID(doc_id)).exists()

            # Deleting while the model is running cannot resurrect a document.
            upload2 = await client.post("/documents/upload", files={"file": ("scan.pdf", b"%PDF-1.4 test")}, headers=headers)
            second_id = upload2.json()["document"]["id"]
            async def deleted_during_parse(*args):
                assert (await client.delete(f"/documents/{second_id}", headers=headers)).status_code == 200
                return response
            monkeypatch.setattr("app.document_worker.parse_document", deleted_during_parse)
            assert await process_next_document()
            async with async_session_factory() as session:
                assert await session.get(Document, uuid.UUID(second_id)) is None
                assert not (await session.execute(select(DocumentChunk).where(DocumentChunk.document_id == uuid.UUID(second_id)))).all()
    finally:
        async with async_session_factory() as session:
            await session.execute(delete(User).where(User.email.in_([email, email_b])))
            await session.commit()
