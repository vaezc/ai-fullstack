"""Real HTTP -> parser -> PostgreSQL -> retrieval smoke test, with an isolated user."""
import argparse
import asyncio
import json
import secrets
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--ask-model", action="store_true")
    args = parser.parse_args()
    report = {"checks": [], "files": []}
    email = f"ocr-smoke-{uuid.uuid4().hex}@example.com"
    user_id = None
    uploaded_ids = []
    try:
        async with httpx.AsyncClient(base_url=args.base_url, timeout=120, trust_env=False) as client:
            ready = await client.get("/health/ready")
            assert ready.status_code == 200
            report["checks"].append({"health": ready.json()["checks"]})
            password = secrets.token_urlsafe(24)
            reg = await client.post("/users", json={"email": email, "display_name": "OCR实测", "password": password})
            assert reg.status_code == 201, reg.status_code
            user_id = reg.json()["user"]["id"]
            # Registration sets the HttpOnly session cookie, just as in the UI.
            for filename in ("scan.pdf", "table.pdf", "screenshot.png"):
                start = time.perf_counter()
                path = ROOT / ".data" / "parser-evaluation" / filename
                with path.open("rb") as source:
                    upload = await client.post("/documents/upload", files={"file": (filename, source)})
                assert upload.status_code == 202, upload.text
                document_id = upload.json()["document"]["id"]
                uploaded_ids.append(document_id)
                document = None
                for _ in range(500):
                    await asyncio.sleep(3)
                    listing = await client.get("/documents")
                    assert listing.status_code == 200, listing.text
                    document = next(d for d in listing.json()["documents"] if d["id"] == document_id)
                    if document["status"] in {"ready", "failed"}:
                        break
                assert document["status"] == "ready", document
                original = await client.get(f"/documents/{document_id}/source")
                assert original.content == path.read_bytes()
                search = await client.post("/documents/search", json={"query": "武汉出差住宿费每晚不超过多少元", "top_k": 10})
                assert search.status_code == 200
                hits = [h for h in search.json()["results"] if h["document_id"] == document_id]
                assert hits and all(h["page_number"] >= 1 for h in hits)
                assert any("350" in h["content"] for h in hits)
                report["files"].append({"file": filename, "document_id": document_id,
                    "seconds_upload_to_ready": round(time.perf_counter() - start, 2),
                    "chunk_count": document["chunk_count"], "embedding_provider": search.json()["embedding_provider"],
                    "hit_pages": sorted(set(h["page_number"] for h in hits)),
                    "has_table_hit": any(h["block_type"] == "table" for h in hits), "source_matches": True})
                print(json.dumps(report["files"][-1], ensure_ascii=False), flush=True)
            if args.ask_model:
                conv = await client.post("/conversations", json={})
                conv_id = conv.json()["conversation"]["id"]
                answer = await client.post(f"/conversations/{conv_id}/messages/stream",
                    json={"content": "武汉出差住宿费每晚不超过多少元？请根据知识库回答并注明依据。", "rag_enabled": True})
                events = []
                for block in answer.text.split("\n\n"):
                    lines = block.splitlines()
                    name = next((line[7:] for line in lines if line.startswith("event: ")), "")
                    raw = next((line[6:] for line in lines if line.startswith("data: ")), "")
                    if raw:
                        events.append((name, json.loads(raw)))
                assert not any(name == "error" for name, _ in events), events
                meta = next(data for name, data in events if name == "meta")
                text = "".join(data["content"] for name, data in events if name == "delta")
                report["answer"] = {"provider": meta["provider"], "content": text,
                                    "citations": meta["citations"]}
                assert "350" in "".join(text.split()), report["answer"]
                assert meta["citations"] and all(c["page_number"] for c in meta["citations"])
            (ROOT / ".data" / "parser-evaluation" / "http-smoke-report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        (ROOT / ".data" / "parser-evaluation" / "http-smoke-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        # Remove only the throwaway account created by this invocation.
        # The smoke test may target a remote/containerized stack whose database is
        # not reachable from the host via the local dev .env, so cleanup is best-effort.
        if user_id:
            try:
                from sqlalchemy import delete
                from app.db.session import async_session_factory, close_db
                from app.models import User
                from app.services.document_storage import remove_document_files
                for document_id in uploaded_ids:
                    remove_document_files(uuid.UUID(user_id), uuid.UUID(document_id))
                async with async_session_factory() as session:
                    await session.execute(delete(User).where(User.id == uuid.UUID(user_id), User.email == email))
                    await session.commit()
                await close_db()
            except Exception as exc:
                print(f"[warn] cleanup skipped: {exc.__class__.__name__}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
