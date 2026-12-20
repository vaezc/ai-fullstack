from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic_settings import BaseSettings, SettingsConfigDict

_CONFIG_PATH = Path(__file__).resolve()
ROOT_ENV_FILE = (
    _CONFIG_PATH.parents[4] / ".env"
    if len(_CONFIG_PATH.parents) > 4
    else _CONFIG_PATH.parents[-1] / ".env"
)
DEFAULT_DEV_JWT_SECRET = "dev-only-change-me-in-production-32bytes"


class Settings(BaseSettings):
    app_env: str = "development"
    api_port: int = 8000
    cors_origins: str = "http://localhost:3000"
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/ai_fullstack"
    db_echo: bool = False
    redis_url: str = "redis://localhost:6379/0"
    embedding_dim: int = 768

    jwt_secret: str = DEFAULT_DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    auth_cookie_name: str = "access_token"
    auth_cookie_secure: bool = False
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    rate_limit_enabled: bool = True
    rate_limit_auth_requests: int = 10
    rate_limit_auth_window_seconds: int = 60
    rate_limit_api_requests: int = 60
    rate_limit_api_window_seconds: int = 60
    rate_limit_llm_requests: int = 10
    rate_limit_llm_window_seconds: int = 60

    register_invite_code: str = ""

    llm_api_base: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 60.0
    llm_context_messages: int = 20
    llm_max_context_tokens: int = 6000
    llm_max_input_chars: int = 4000
    llm_max_output_tokens: int = 0
    llm_daily_user_limit: int = 0
    llm_daily_global_limit: int = 0
    agent_max_steps: int = 4
    llm_system_prompt: str = (
        "You are a helpful AI Full-Stack assistant. Answer clearly and concisely."
    )

    embedding_api_base: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "embeddinggemma-2"
    rag_chunk_size: int = 500
    rag_chunk_overlap: int = 80
    rag_top_k: int = 3
    rag_retrieval_mode: Literal["hybrid", "vector", "lexical"] = "hybrid"
    rag_rrf_k: int = 60
    rag_min_score: float = 0.0
    rag_rerank_api_base: str = ""
    rag_rerank_api_key: str = ""
    rag_rerank_model: str = ""
    rag_max_file_bytes: int = 2 * 1024 * 1024
    document_async_upload_enabled: bool = True
    document_parser_url: str = "http://127.0.0.1:8010"
    document_parser_timeout_seconds: float = 1920.0
    document_storage_dir: str = str(ROOT_ENV_FILE.parent / ".data" / "documents")
    document_max_file_bytes: int = 20 * 1024 * 1024
    document_max_pages: int = 30
    document_max_parsed_chars: int = 1_000_000

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def async_database_url(self) -> str:
        return normalize_async_database_url(self.database_url)

    @property
    def is_document_async_upload_available(self) -> bool:
        return self.document_async_upload_enabled and bool(self.document_parser_url.strip())


def normalize_async_database_url(raw_url: str) -> str:
    """Normalize standard PostgreSQL URLs (e.g. Neon) for SQLAlchemy + asyncpg."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    parts = urlsplit(url)
    if not parts.query:
        return url

    params: list[tuple[str, str]] = []
    has_ssl = False
    sslmode_value: str | None = None
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lower_key = key.lower()
        if lower_key == "channel_binding":
            continue
        if lower_key == "sslmode":
            sslmode_value = value.lower()
            continue
        if lower_key == "ssl":
            has_ssl = True
        params.append((key, value))

    if sslmode_value and not has_ssl and sslmode_value != "disable":
        params.append(("ssl", sslmode_value))

    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def validate_security_settings(settings: Settings) -> None:
    """Reject insecure default or short JWT secrets outside development."""
    if settings.app_env != "development" and (
        settings.jwt_secret == DEFAULT_DEV_JWT_SECRET or len(settings.jwt_secret) < 32
    ):
        raise RuntimeError(
            "JWT_SECRET must be set to a strong secret (>= 32 chars) outside development."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
