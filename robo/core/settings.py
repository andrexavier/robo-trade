from decimal import Decimal

from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str
    TEST_DATABASE_URL: str | None = None
    QUERY_TIMEOUT: int = 2
    SLOW_QUERY_THRESHOLD: float = 1.0
    LOG_LEVEL: str = "INFO"

    # Custos estimados por contrato, por lado (entrada ou saída). Conferir na nota da corretora.
    FEE_PER_CONTRACT_WIN: Decimal = Decimal("0.30")
    FEE_PER_CONTRACT_WDO: Decimal = Decimal("1.20")
    # Escorregamento, em tiques contra nós, em ordens a mercado e stops.
    SLIPPAGE_TICKS: int = 1


settings = AppSettings()
