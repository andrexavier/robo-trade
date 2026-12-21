import re
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel

_DANGEROUS_PATTERNS = [
    r"javascript:",
    r"on\w+\s*=",
    r"<script",
    r"</script>",
    r"vbscript:",
    r"data:text/html",
]


def sanitize_string(value: str) -> str:
    value = re.sub(r"<[^>]+>", "", value)
    for pattern in _DANGEROUS_PATTERNS:
        value = re.sub(pattern, "", value, flags=re.IGNORECASE)
    return value.strip()


class ValidatedModel(BaseModel):
    """Base dos schemas: limpa strings de entrada antes da validação."""

    def __init__(self, **data: Any):
        for field_name, value in data.items():
            if isinstance(value, str):
                data[field_name] = sanitize_string(value)
        super().__init__(**data)


@AfterValidator
def _not_empty_string(value: str | None) -> str:
    if value is None or not value.strip():
        raise ValueError("String cannot be empty")
    return value.strip()


NotEmptyString = Annotated[str, _not_empty_string]
