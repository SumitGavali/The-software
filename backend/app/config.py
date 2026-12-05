from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./rfq_intelligence.db"
    secret_key: str = "development-only-change-before-deploy"
    storage_path: Path = Path("./storage")
    max_upload_bytes: int = 25 * 1024 * 1024
    access_token_minutes: int = 60
    google_client_id: str | None = None
    ocr_enabled: bool = False
    environment: str = "development"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.environment.lower() in {"production", "prod"} and (
        len(settings.secret_key) < 32 or settings.secret_key == "development-only-change-before-deploy"
    ):
        raise RuntimeError("Set a strong SECRET_KEY before running in production.")
    settings.storage_path.mkdir(parents=True, exist_ok=True)
    return settings
