import uuid

from sqlalchemy import func, select

from app.db.session import async_session_factory
from app.models import Conversation, Document, DocumentChunk, Message, TokenUsageLog, User


def _unit_vector(dim_index: int, dims: int = 1536) -> list[float]:
    vec = [0.0] * dims
    vec[dim_index] = 1.0
    return vec


async def test_models_crud_cascade_and_pgvector_search() -> None:
    user_id = uuid.uuid4()
    test_email = f"day2-{user_id.hex[:8]}@example.com"

    try:
        async with async_session_factory() as session:
            user = User(
                id=user_id,
                email=test_email,
                hashed_password="hashed-placeholder-password",
                display_name="Day 2 Tester",
            )
            conversation = Conversation(
                user=user,
                title="RAG Architecture Discussion",
                model="gpt-4o-mini",
            )
            user_message = Message(
                conversation=conversation,
                role="user",
                content="How does pgvector HNSW work?",
                metadata_json={"source": "integration-test"},
            )
            document = Document(
                user=user,
                filename="architecture.md",
                content_type="text/markdown",
                file_size=256,
                status="ready",
            )
            chunk_primary = DocumentChunk(
                document=document,
                chunk_index=0,
                content="pgvector supports HNSW cosine similarity search.",
                token_count=9,
                embedding=_unit_vector(0),
                metadata_json={"page": 1},
            )
            chunk_secondary = DocumentChunk(
                document=document,
                chunk_index=1,
                content="Redis handles rate limiting and caching.",
                token_count=7,
                embedding=_unit_vector(1),
                metadata_json={"page": 2},
            )

            session.add_all(
                [user, conversation, user_message, document, chunk_primary, chunk_secondary]
            )
            await session.flush()

            usage_log = TokenUsageLog(
                user=user,
                conversation_id=conversation.id,
                message_id=user_message.id,
                model="gpt-4o-mini",
                prompt_tokens=12,
                completion_tokens=24,
                total_tokens=36,
            )
            session.add(usage_log)
            await session.commit()

            doc_id = document.id

        async with async_session_factory() as session:
            query_vec = _unit_vector(0)
            stmt = (
                select(DocumentChunk)
                .where(DocumentChunk.document_id == doc_id)
                .order_by(DocumentChunk.embedding.cosine_distance(query_vec))
            )
            ranked_chunks = (await session.execute(stmt)).scalars().all()

            assert len(ranked_chunks) == 2
            assert ranked_chunks[0].chunk_index == 0
            assert "pgvector" in ranked_chunks[0].content
            assert ranked_chunks[1].chunk_index == 1
    finally:
        async with async_session_factory() as cleanup_session:
            existing_user = await cleanup_session.get(User, user_id)
            if existing_user is not None:
                await cleanup_session.delete(existing_user)
                await cleanup_session.commit()

    async with async_session_factory() as verify_session:
        remaining_users = await verify_session.scalar(
            select(func.count()).select_from(User).where(User.id == user_id)
        )
        remaining_convs = await verify_session.scalar(
            select(func.count()).select_from(Conversation).where(Conversation.user_id == user_id)
        )
        remaining_docs = await verify_session.scalar(
            select(func.count()).select_from(Document).where(Document.user_id == user_id)
        )
        remaining_usage = await verify_session.scalar(
            select(func.count()).select_from(TokenUsageLog).where(TokenUsageLog.user_id == user_id)
        )
        assert remaining_users == 0
        assert remaining_convs == 0
        assert remaining_docs == 0
        assert remaining_usage == 0
