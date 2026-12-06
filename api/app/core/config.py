from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENV: str = "development"
    DATABASE_URL: str = "postgresql+asyncpg://catalogue:catalogue@localhost:5432/catalogue"
    REDIS_URL: str = "redis://localhost:6379/0"

    S3_ENDPOINT: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "catalogue"

    JWT_SECRET: str = "dev_secret_change_me"
    COOKIE_NAME: str = "catalogue_session"
    COOKIE_SECURE: bool = False
    JWT_EXPIRE_HOURS: int = 12
    JWT_ISSUER: str = "catalogiq-api"
    JWT_AUDIENCE: str = "catalogiq-web"
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]
    INTERNAL_METRICS_TOKEN: str = ""
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60
    TRUSTED_PROXY_CIDRS: list[str] = ["127.0.0.1/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]

    MAX_UPLOAD_BYTES: int = 20_000_000

    # Seed
    SEED_ADMIN_EMAIL: str = "admin@example.com"
    SEED_ADMIN_PASSWORD: str = "changeme123"

    # AI Multi-Model (Groq default)
    AI_DEFAULT_PROVIDER: str = "groq"
    AI_DEFAULT_MODEL: str = "openai/gpt-oss-120b"
    GROQ_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    GOOGLE_API_KEY: str = ""
    AI_TIMEOUT_SECONDS: int = 30
    ALLOW_HASH_EMBEDDINGS: bool = True


settings = Settings()


def validate_production_settings(cfg: Settings | None = None) -> None:
    """Fail fast in production if insecure defaults are still configured."""
    s = cfg or settings
    if s.ENV.lower() != "production":
        return
    weak_secrets = {"dev_secret_change_me", "change_me_before_production", ""}
    if s.JWT_SECRET in weak_secrets or len(s.JWT_SECRET) < 32:
        raise RuntimeError("Production requires JWT_SECRET to be at least 32 characters and non-default.")
    if not s.COOKIE_SECURE:
        raise RuntimeError("Production requires COOKIE_SECURE=True for HTTPS session cookies.")
