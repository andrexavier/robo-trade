import pytest
from pydantic import ValidationError

from robo.core.date_utils import timezone_now
from robo.core.validation import NotEmptyString, ValidatedModel


class _SampleSchema(ValidatedModel):
    name: NotEmptyString
    note: NotEmptyString | None = None


@pytest.mark.unit
class TestTimezoneNow:
    def test_returns_aware_datetime(self):
        assert timezone_now().tzinfo is not None


@pytest.mark.unit
class TestValidatedModel:
    def test_strips_html_tags(self):
        schema = _SampleSchema(name="<b>WIN</b>")
        assert schema.name == "WIN"

    def test_strips_whitespace(self):
        schema = _SampleSchema(name="  WDO  ")
        assert schema.name == "WDO"

    @pytest.mark.parametrize("value", ["", "   ", "<i></i>"])
    def test_rejects_empty_string(self, value: str):
        with pytest.raises(ValidationError):
            _SampleSchema(name=value)

    def test_optional_field_accepts_none(self):
        assert _SampleSchema(name="WIN").note is None
