"""Test OpenAPI documentation."""

import pytest
from httpx import ASGITransport, AsyncClient


@pytest.mark.asyncio
async def test_openapi_json_available():
    """Test OpenAPI JSON schema is available."""
    from services.dashboard.app import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/openapi.json")

    assert response.status_code == 200
    data = response.json()
    assert "openapi" in data
    assert "info" in data
    assert data["info"]["title"] == "KIS Unified Trading Dashboard"


@pytest.mark.asyncio
async def test_openapi_has_tags():
    """Test OpenAPI schema includes tags for organization."""
    from services.dashboard.app import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/openapi.json")

    data = response.json()
    assert "tags" in data
    tag_names = [tag["name"] for tag in data["tags"]]
    assert tag_names == ["tos"]


@pytest.mark.parametrize(
    "path", [pytest.param("/docs", id="docs"), pytest.param("/redoc", id="redoc")]
)
@pytest.mark.asyncio
async def test_documentation_endpoint_available(path):
    from services.dashboard.app import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(path)

    assert response.status_code in [200, 307]
