from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

API_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(API_ROOT / ".env", API_ROOT.parent.parent / ".env"), extra="ignore")

    app_version: str = "0.1.0"
    database_url: str = f"sqlite:///{(API_ROOT / 'data' / 'signalsleuth.db').as_posix()}"
    storage_dir: Path = API_ROOT / "data" / "files"
    max_upload_mb: int = 200
    cors_origins: str = "http://localhost:3000"
    auto_migrate: bool = True
    log_level: str = "INFO"

    # Groq (consumed by the LLM manager in Phase 3; only presence is reported now)
    groq_api_key: str = ""
    groq_model: str = ""
    groq_max_concurrent_requests: int = 1
    groq_max_retries: int = 3
    groq_request_timeout: float = 45
    groq_max_completion_tokens: int = 1200
    groq_rpm_safety_limit: int = 7
    groq_tpm_safety_limit: int = 0  # 0 disables the token-per-minute guard
    groq_daily_request_limit: int = 0  # 0 disables the rolling 24 h request cap
    groq_max_queue_wait: float = 30  # longest a call waits for limiter room before falling back
    groq_cache_ttl: float = 3600

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        # The project's .env beats machine-wide environment variables, so a stale global GROQ_API_KEY cannot shadow it.
        return (init_settings, dotenv_settings, env_settings, file_secret_settings)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
