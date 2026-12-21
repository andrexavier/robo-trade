from datetime import UTC, datetime
from zoneinfo import ZoneInfo

B3_TZ = ZoneInfo("America/Sao_Paulo")


def timezone_now() -> datetime:
    return datetime.now(UTC)


def b3_now() -> datetime:
    """Hora atual no fuso da B3, para regras de horário do pregão."""
    return timezone_now().astimezone(B3_TZ)
