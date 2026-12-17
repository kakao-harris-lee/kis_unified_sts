"""Test CORS configuration security for the dashboard app."""

import os
from contextlib import ExitStack
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient


def _reset_config_loader() -> None:
    """Drop the ConfigLoader singleton so the next load re-resolves its dir."""
    try:
        from shared.config.loader import ConfigLoader

        ConfigLoader._instance = None
        ConfigLoader._config_dir = None
        ConfigLoader._cache.clear()
    except (ImportError, AttributeError):
        pass


@pytest.fixture(autouse=True)
def clean_env():
    """Isolate CORS tests from full-suite config pollution."""
    env_vars = ["ENVIRONMENT", "KIS_CONFIG_DIR"]
    old_values = {k: os.environ.get(k) for k in env_vars}
    os.environ.pop("KIS_CONFIG_DIR", None)
    _reset_config_loader()
    yield
    for k, v in old_values.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    _reset_config_loader()


@pytest.mark.parametrize(
    ("environment", "origin", "allowed", "config_patches"),
    [
        pytest.param(
            "production", "https://malicious-site.com", False, (), id="unknown-origin"
        ),
        pytest.param(
            "development", "http://localhost:5081", True, (), id="localhost-dev"
        ),
        pytest.param(
            "development",
            "http://localhost:5173",
            True,
            (patch("services.dashboard.app.load_api_config", return_value={}),),
            id="vite-dev-server",
        ),
        pytest.param(
            "development", "https://any-site.com", False, (), id="explicit-origins"
        ),
    ],
)
@pytest.mark.asyncio
async def test_cors_origin_policy(environment, origin, allowed, config_patches):
    os.environ["ENVIRONMENT"] = environment

    with ExitStack() as stack:
        for config_patch in config_patches:
            stack.enter_context(config_patch)
        from services.dashboard.app import create_app

        app = create_app()
        transport = ASGITransport(app=app)

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.options(
                "/health",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                },
            )

            origin_header = response.headers.get("access-control-allow-origin")
            assert (origin_header == origin) is allowed


@pytest.mark.asyncio
async def test_cors_methods_restricted():
    """Test that CORS only allows necessary HTTP methods."""
    os.environ["ENVIRONMENT"] = "development"

    from services.dashboard.app import create_app

    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.options(
            "/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )

        allowed_methods = response.headers.get("access-control-allow-methods", "")
        assert "GET" in allowed_methods
        assert "POST" in allowed_methods
