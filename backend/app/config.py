from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Env-driven settings (reads .env / ../.env)."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    firebase_project_id: str = ""
    firebase_credentials: str = ""
    gemini_api_key: str
    base_url: str = "http://localhost:8000"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    guest_enabled: bool = True
    ip_salt: str = "change-me"
    embed_model: str = "gemini-embedding-001"
    embed_dim: int = 768
    gen_model: str = "gemini-3.5-flash-lite"
    max_distance: float = 0.6
    max_bytes: int = 5_000_000
    max_chunks: int = 300


settings = Settings()
