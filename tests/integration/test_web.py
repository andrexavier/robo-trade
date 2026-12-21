import pytest
from fastapi import status
from httpx import AsyncClient


@pytest.mark.integration
class TestWebPanel:
    async def test_serves_panel_at_root(self, test_client: AsyncClient):
        response = await test_client.get("/")
        assert response.status_code == status.HTTP_200_OK
        assert "text/html" in response.headers["content-type"]
        assert "/app.js" in response.text

    @pytest.mark.parametrize("path", ["/app.js", "/style.css", "/vendor/lightweight-charts.js"])
    async def test_serves_assets(self, test_client: AsyncClient, path: str):
        response = await test_client.get(path)
        assert response.status_code == status.HTTP_200_OK

    async def test_api_routes_take_precedence(self, test_client: AsyncClient):
        response = await test_client.get("/health")
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["status"] == "ok"
