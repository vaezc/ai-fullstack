from fastapi import Response

from app.core.config import Settings, normalize_async_database_url
from app.core.security import clear_auth_cookie, set_auth_cookie


def test_normalize_neon_database_url():
    raw = "postgresql://user:pass@ep-cool-123.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert (
        normalize_async_database_url(raw)
        == "postgresql+asyncpg://user:pass@ep-cool-123.us-east-2.aws.neon.tech/neondb?ssl=require"
    )


def test_normalize_postgres_scheme_and_disable_sslmode():
    raw = "postgres://u:p@db.example.com:5432/app?sslmode=disable&application_name=api"
    assert (
        normalize_async_database_url(raw)
        == "postgresql+asyncpg://u:p@db.example.com:5432/app?application_name=api"
    )


def test_normalize_preserves_existing_ssl_param():
    raw = "postgresql+asyncpg://u:p@db.example.com:5432/app?ssl=require"
    assert normalize_async_database_url(raw) == raw


def test_cross_site_cookie_samesite_none():
    settings = Settings(
        auth_cookie_name="access_token",
        auth_cookie_secure=True,
        auth_cookie_samesite="none",
    )
    resp = Response()
    set_auth_cookie(resp, "tok123", 3600, settings=settings)
    header = resp.headers["set-cookie"].lower()
    assert "httponly" in header
    assert "secure" in header
    assert "samesite=none" in header

    logout_resp = Response()
    clear_auth_cookie(logout_resp, settings=settings)
    logout_header = logout_resp.headers["set-cookie"].lower()
    assert "samesite=none" in logout_header
    assert "secure" in logout_header
