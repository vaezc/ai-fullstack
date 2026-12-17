from functools import lru_cache
from pathlib import Path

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

    rate_limit_enabled: bool = True
    rate_limit_auth_requests: int = 10
    rate_limit_auth_window_seconds: int = 60
    rate_limit_api_requests: int = 60
    rate_limit_api_window_seconds: int = 60

    llm_api_base: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 60.0
    llm_context_messages: int = 20
    llm_system_prompt: str = (
        "You are a helpful AI Full-Stack assistant. Answer clearly and concisely."
    )

    embedding_api_base: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "embeddinggemma-2"
    rag_chunk_size: int = 500
    rag_chunk_overlap: int = 80
    rag_top_k: int = 3
    rag_max_file_bytes: int = 2 * 1024 * 1024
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
