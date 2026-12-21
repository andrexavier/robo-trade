from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str
    TEST_DATABASE_URL: str | None = None
    QUERY_TIMEOUT: int = 2
    SLOW_QUERY_THRESHOLD: float = 1.0
    LOG_LEVEL: str = "INFO"


settings = AppSettings()
