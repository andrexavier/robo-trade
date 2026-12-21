import asyncio
from unittest.mock import patch

import pytest
from fastapi import status
from httpx import AsyncClient


@pytest.mark.integration
class TestHealthEndpoint:
    async def test_reports_database_ok(self, test_client: AsyncClient):
        response = await test_client.get("/health")
        assert response.status_code == status.HTTP_200_OK

        data = response.json()
        assert data["status"] == "ok"
        assert data["database"] is True

    async def test_reports_degraded_when_query_times_out(self, test_client: AsyncClient):
        async def _slow_scalar(*_args, **_kwargs):
            await asyncio.sleep(10)

        with (
            patch("robo.core.settings.settings.QUERY_TIMEOUT", 0.05),
            patch("sqlalchemy.ext.asyncio.AsyncSession.scalar", _slow_scalar),
        ):
            response = await test_client.get("/health")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "degraded"
        assert data["database"] is False
