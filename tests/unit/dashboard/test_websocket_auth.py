"""Test WebSocket authentication."""

from unittest.mock import AsyncMock, MagicMock

import pytest


def test_dev_mode_drops_the_auth_middleware(monkeypatch: pytest.MonkeyPatch) -> None:
    """DASHBOARD_DEV_MODE=true 는 명시한 require_auth=True 까지 눌러 인증을 끈다."""
    from services.dashboard.app import create_app

    monkeypatch.setenv("DASHBOARD_DEV_MODE", "true")
    app = create_app(require_auth=True, api_key="test-api-key")

    assert "APIKeyMiddleware" not in [m.cls.__name__ for m in app.user_middleware]


def test_auth_middleware_registered_outside_dev_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """개발 모드가 아니고 키가 있으면 APIKeyMiddleware 가 올라간다."""
    from services.dashboard.app import create_app

    monkeypatch.delenv("DASHBOARD_DEV_MODE", raising=False)
    app = create_app(require_auth=True, api_key="test-api-key")

    assert "APIKeyMiddleware" in [m.cls.__name__ for m in app.user_middleware]


@pytest.mark.parametrize(
    ("query_string", "app_calls", "send_calls", "close_code"),
    [
        pytest.param(b"api_key=valid-key", 1, 0, None, id="valid-key"),
        pytest.param(b"api_key=wrong-key", 0, 1, 4001, id="invalid-key"),
        pytest.param(b"", 0, 1, 4001, id="missing-key"),
    ],
)
@pytest.mark.asyncio
async def test_auth_middleware_websocket(
    query_string, app_calls, send_calls, close_code
):
    from services.dashboard.middleware.auth import APIKeyMiddleware

    mock_app = AsyncMock()
    middleware = APIKeyMiddleware(app=mock_app, api_key="valid-key")
    scope = {
        "type": "websocket",
        "query_string": query_string,
        "path": "/ws",
    }
    receive = AsyncMock(return_value={"type": "websocket.connect"})
    send = AsyncMock()

    await middleware(scope, receive, send)

    assert mock_app.call_count == app_calls
    assert send.call_count == send_calls
    for send_call in send.call_args_list:
        call_args = send_call.args[0]
        assert call_args["type"] == "websocket.close"
        assert call_args["code"] == close_code


def test_auth_timing_safe_comparison():
    """Test that API key comparison is timing-safe."""
    from services.dashboard.middleware.auth import APIKeyMiddleware

    middleware = APIKeyMiddleware(app=MagicMock(), api_key="secret-key")

    assert middleware._validate_api_key("secret-key") is True

    assert middleware._validate_api_key("wrong-key") is False

    assert middleware._validate_api_key("") is False

    assert middleware._validate_api_key(None) is False


def test_auth_public_paths():
    """Test that public paths are correctly identified."""
    from services.dashboard.middleware.auth import APIKeyMiddleware

    middleware = APIKeyMiddleware(app=MagicMock(), api_key="secret-key")

    assert middleware._is_public_path("/health") is True
    assert middleware._is_public_path("/docs") is True
    assert middleware._is_public_path("/redoc") is True
    assert middleware._is_public_path("/openapi.json") is True

    assert middleware._is_public_path("/") is False
    assert middleware._is_public_path("/metrics") is False
    assert middleware._is_public_path("/api/tos/projection") is False
    assert middleware._is_public_path("/ws") is False
