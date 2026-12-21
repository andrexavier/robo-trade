from enum import StrEnum

from robo.core.validation import ValidatedModel


class HealthStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"


class HealthSchema(ValidatedModel):
    status: HealthStatus
    database: bool
