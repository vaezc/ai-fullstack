import uuid
import logging

import pytest
from httpx import ASGITransport, AsyncClient
from pwdlib import PasswordHash
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.session import async_session_factory, engine, get_db
from app.main import app
from app.models import User


@pytest.fixture
def registration_payload():
    return {
        "email": f"signup-{uuid.uuid4().hex}@example.com",
        "display_name": "注册测试",
        "password": "Demo-password-42!",
    }


async def remove_user(email):
    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.email == email.lower()))
        await session.commit()


async def test_registration_persists_hash_and_real_trace(registration_payload):
    payload = {**registration_payload, "email": registration_payload["email"].upper()}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/users", json=payload)
        assert response.status_code == 201
        data = response.json()
        assert data["request_id"] == response.headers["X-Request-ID"]
        assert data["user"]["email"] == registration_payload["email"]
        assert "password" not in data["user"]
        assert "hashed_password" not in data["user"]
        assert payload["password"] not in response.text
        events = [step["event"] for step in data["trace"]]
        assert events.index("session.flushed") < events.index("transaction.committed")
        assert any("INSERT INTO users" in step.get("statement", "") for step in data["trace"])
        async with async_session_factory() as session:
            saved = await session.get(User, uuid.UUID(data["user"]["id"]))
            assert saved is not None
            assert saved.display_name == "注册测试"
            assert saved.hashed_password != payload["password"]
            assert PasswordHash.recommended().verify(payload["password"], saved.hashed_password)
    finally:
        await remove_user(registration_payload["email"])


async def test_duplicate_email_returns_conflict_and_leaves_one_user(registration_payload):
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            first = await client.post("/users", json=registration_payload)
            second = await client.post("/users", json=registration_payload)
        assert first.status_code == 201
        assert second.status_code == 409
        assert "request_id" in second.json()
        assert registration_payload["password"] not in second.text
        assert not any(step["event"] == "transaction.committed" for step in second.json()["trace"])
        async with async_session_factory() as session:
            count = await session.scalar(select(func.count()).select_from(User).where(User.email == registration_payload["email"]))
            assert count == 1
    finally:
        await remove_user(registration_payload["email"])


@pytest.mark.parametrize("changes", [{"email": "not-an-email"}, {"password": "s3cr3t"}, {"display_name": " "}])
async def test_invalid_registration_never_echoes_password(registration_payload, changes):
    payload = {**registration_payload, **changes}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/users", json=payload)
    assert response.status_code == 422
    assert payload["password"] not in response.text
    assert "input" not in response.json()["detail"][0]
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
    async with async_session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(User).where(User.email == payload["email"]))
        assert count == 0


async def test_production_response_does_not_expose_trace(registration_payload, monkeypatch, caplog):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "app_env", "production")
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/users", json=registration_payload)
            invalid = await client.post("/users", json={**registration_payload, "password": "short"})
        assert response.status_code == 201
        assert "trace" not in response.json()
        assert "trace" not in invalid.json()
        assert not any("stage=" in record.getMessage() for record in caplog.records)
    finally:
        await remove_user(registration_payload["email"])


async def test_unavailable_database_returns_json_503_with_request_id(registration_payload):
    broken_engine = create_async_engine(engine.url.set(host="127.0.0.1", port=1),
                                        connect_args={"timeout": 0.5}, hide_parameters=True)
    factory = async_sessionmaker(broken_engine)

    async def unavailable_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = unavailable_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as client:
            response = await client.post("/users", json=registration_payload)
        assert response.status_code == 503
        assert response.json()["request_id"] == response.headers["X-Request-ID"]
        assert registration_payload["password"] not in response.text
    finally:
        app.dependency_overrides.pop(get_db, None)
        await broken_engine.dispose()
