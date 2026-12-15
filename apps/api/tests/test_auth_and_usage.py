import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.config import DEFAULT_DEV_JWT_SECRET, Settings, get_settings, validate_security_settings
from app.db.redis import get_redis
from app.db.session import async_session_factory
from app.main import app
from app.models import User


def _new_user_payload() -> dict[str, str]:
    return {
        "email": f"auth-{uuid.uuid4().hex}@example.com",
        "display_name": "鉴权测试",
        "password": "Day3-password-99!",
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


async def test_login_cookie_bearer_me_and_logout_flow() -> None:
    payload = _new_user_payload()
    test_ip = f"198.51.100.{uuid.uuid4().int % 200 + 10}"
    rate_key = f"rate_limit:auth_login:{test_ip}"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            reg = await client.post("/users", json=payload)
            assert reg.status_code == 201
            assert get_settings().auth_cookie_name in reg.cookies

            bad_login = await client.post(
                "/auth/login",
                json={"email": payload["email"], "password": "wrong-password"},
                headers={"X-Forwarded-For": test_ip},
            )
            assert bad_login.status_code == 401
            assert "request_id" in bad_login.json()
            assert "wrong-password" not in bad_login.text

            good_login = await client.post(
                "/auth/login",
                json={"email": payload["email"].upper(), "password": payload["password"]},
                headers={"X-Forwarded-For": test_ip},
            )
            assert good_login.status_code == 200
            data = good_login.json()
            assert data["user"]["email"] == payload["email"]
            assert data["token_type"] == "bearer"
            assert payload["password"] not in good_login.text
            assert "httponly" in good_login.headers.get("set-cookie", "").lower()

            me_cookie = await client.get("/auth/me")
            assert me_cookie.status_code == 200
            assert me_cookie.json()["user"]["email"] == payload["email"]
            assert any(step["event"] == "auth.verified" for step in me_cookie.json()["trace"])

            logout_res = await client.post("/auth/logout")
            assert logout_res.status_code == 200
            assert logout_res.json()["ok"] is True

            me_after_logout = await client.get("/auth/me")
            assert me_after_logout.status_code == 401
            assert "request_id" in me_after_logout.json()

            me_bearer = await client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {data['access_token']}"},
            )
            assert me_bearer.status_code == 200
            assert me_bearer.json()["user"]["id"] == data["user"]["id"]

            me_bad_bearer = await client.get(
                "/auth/me",
                headers={"Authorization": "Bearer invalid.jwt.token"},
            )
            assert me_bad_bearer.status_code == 401
    finally:
        await _cleanup_user(payload["email"])
        await _cleanup_rate_limit_keys(rate_key)


async def test_expired_jwt_is_rejected_with_401() -> None:
    settings = get_settings()
    expired_token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "type": "access",
            "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert res.status_code == 401
    assert "request_id" in res.json()


async def test_redis_rate_limit_blocks_after_threshold_with_429(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "rate_limit_auth_requests", 2)
    monkeypatch.setattr(get_settings(), "rate_limit_auth_window_seconds", 60)
    test_ip = f"198.51.100.{uuid.uuid4().int % 200 + 10}"
    rate_key = f"rate_limit:auth_login:{test_ip}"
    body = {"email": "nobody@example.com", "password": "some-password"}

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            first = await client.post("/auth/login", json=body, headers={"X-Forwarded-For": test_ip})
            second = await client.post("/auth/login", json=body, headers={"X-Forwarded-For": test_ip})
            third = await client.post("/auth/login", json=body, headers={"X-Forwarded-For": test_ip})

        assert first.status_code == 401
        assert first.headers["X-RateLimit-Limit"] == "2"
        assert first.headers["X-RateLimit-Remaining"] == "1"

        assert second.status_code == 401
        assert second.headers["X-RateLimit-Remaining"] == "0"

        assert third.status_code == 429
        assert int(third.headers["Retry-After"]) >= 1
        assert third.headers["X-RateLimit-Remaining"] == "0"
        third_json = third.json()
        assert "request_id" in third_json
        assert any(step["event"] == "rate_limit.exceeded" for step in third_json["trace"])
    finally:
        await _cleanup_rate_limit_keys(rate_key)


async def test_usage_summary_aggregates_and_isolates_by_user() -> None:
    user_a = _new_user_payload()
    user_b = _new_user_payload()
    id_a = ""
    id_b = ""

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            unauth = await client.get("/usage/summary")
            assert unauth.status_code == 401

            reg_a = await client.post("/users", json=user_a)
            assert reg_a.status_code == 201
            id_a = reg_a.json()["user"]["id"]
            login_a = await client.post(
                "/auth/login",
                json={"email": user_a["email"], "password": user_a["password"]},
                headers={"X-Forwarded-For": "198.51.100.241"},
            )
            token_a = login_a.json()["access_token"]

            reg_b = await client.post("/users", json=user_b)
            assert reg_b.status_code == 201
            id_b = reg_b.json()["user"]["id"]
            login_b = await client.post(
                "/auth/login",
                json={"email": user_b["email"], "password": user_b["password"]},
                headers={"X-Forwarded-For": "198.51.100.242"},
            )
            token_b = login_b.json()["access_token"]

            r1 = await client.post(
                "/usage/records",
                json={"model": "gpt-4o-mini", "prompt_tokens": 100, "completion_tokens": 50},
                headers={"Authorization": f"Bearer {token_a}"},
            )
            r2 = await client.post(
                "/usage/records",
                json={"model": "gpt-4o-mini", "prompt_tokens": 200, "completion_tokens": 80},
                headers={"Authorization": f"Bearer {token_a}"},
            )
            r3 = await client.post(
                "/usage/records",
                json={"model": "gpt-4o", "prompt_tokens": 40, "completion_tokens": 10},
                headers={"Authorization": f"Bearer {token_a}"},
            )
            rb = await client.post(
                "/usage/records",
                json={"model": "gpt-4o-mini", "prompt_tokens": 999, "completion_tokens": 1},
                headers={"Authorization": f"Bearer {token_b}"},
            )
            assert r1.status_code == 201
            assert r2.status_code == 201
            assert r3.status_code == 201
            assert rb.status_code == 201

            summary_a_res = await client.get(
                "/usage/summary",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert summary_a_res.status_code == 200
            summary_a = summary_a_res.json()["summary"]
            assert summary_a["request_count"] == 3
            assert summary_a["prompt_tokens"] == 340
            assert summary_a["completion_tokens"] == 140
            assert summary_a["total_tokens"] == 480
            assert summary_a["by_model"] == [
                {
                    "model": "gpt-4o-mini",
                    "request_count": 2,
                    "prompt_tokens": 300,
                    "completion_tokens": 130,
                    "total_tokens": 430,
                },
                {
                    "model": "gpt-4o",
                    "request_count": 1,
                    "prompt_tokens": 40,
                    "completion_tokens": 10,
                    "total_tokens": 50,
                },
            ]

            summary_b = (
                await client.get(
                    "/usage/summary",
                    headers={"Authorization": f"Bearer {token_b}"},
                )
            ).json()["summary"]
            assert summary_b["request_count"] == 1
            assert summary_b["total_tokens"] == 1000
    finally:
        await _cleanup_user(user_a["email"])
        await _cleanup_user(user_b["email"])
        await _cleanup_rate_limit_keys(
            "rate_limit:auth_login:198.51.100.241",
            "rate_limit:auth_login:198.51.100.242",
            f"rate_limit:api_usage:{id_a}",
            f"rate_limit:api_usage:{id_b}",
        )

async def test_update_current_user_profile() -> None:
    user_payload = _new_user_payload()
    user_id = ""
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. 未登录调用应返回 401
            unauth = await client.patch("/auth/me", json={"display_name": "新名字"})
            assert unauth.status_code == 401

            # 2. 注册并自动带上 HttpOnly auth cookie
            reg = await client.post("/users", json=user_payload)
            assert reg.status_code == 201
            user_id = reg.json()["user"]["id"]

            # 3. 空白昵称应被 Pydantic strip_name + min_length=1 拦成 422
            blank = await client.patch("/auth/me", json={"display_name": "   "})
            assert blank.status_code == 422

            # 4. 正常更新（验证自动去空格 + 限流头 + 持久化）
            updated = await client.patch("/auth/me", json={"display_name": "  新名字  "})
            assert updated.status_code == 200
            assert updated.json()["user"]["display_name"] == "新名字"
            assert "x-ratelimit-remaining" in updated.headers

            # 5. 重新 GET /auth/me，确认改动已真正 commit 落库
            refreshed = await client.get("/auth/me")
            assert refreshed.status_code == 200
            assert refreshed.json()["user"]["display_name"] == "新名字"
    finally:
        await _cleanup_user(user_payload["email"])
        if user_id:
            await _cleanup_rate_limit_keys(f"rate_limit:api_usage:{user_id}")

def test_validate_security_settings_rejects_default_secret_in_production() -> None:
    prod_default = Settings(app_env="production", jwt_secret=DEFAULT_DEV_JWT_SECRET)
    with pytest.raises(RuntimeError):
        validate_security_settings(prod_default)

    prod_short = Settings(app_env="production", jwt_secret="too-short")
    with pytest.raises(RuntimeError):
        validate_security_settings(prod_short)

    prod_strong = Settings(app_env="production", jwt_secret="x" * 40)
    validate_security_settings(prod_strong)
