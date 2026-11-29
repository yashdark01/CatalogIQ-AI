from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "postgresql+asyncpg://catalogue:catalogue@localhost:5432/catalogue"
    REDIS_URL: str = "redis://localhost:6379/0"

    S3_ENDPOINT: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "catalogue"

    JWT_SECRET: str = "dev_secret_change_me"
    COOKIE_NAME: str = "catalogue_session"
    JWT_EXPIRE_HOURS: int = 12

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


settings = Settings()
