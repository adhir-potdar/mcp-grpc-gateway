from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from gateway.config.loader import AuthConfig, GatewayConfig, ServerConfig
from gateway.auth.middleware import AuthMiddleware
from gateway.tools.registry import ToolRegistry
from gateway.mcp.router import build_router
from fastapi import FastAPI


TEST_API_KEY = "test-secret-key-123"


@pytest.fixture
def auth_config_api_key() -> AuthConfig:
    return AuthConfig(mode="api_key", api_keys=[TEST_API_KEY])


@pytest.fixture
def auth_config_none() -> AuthConfig:
    return AuthConfig(mode="none")


@pytest.fixture
def empty_registry() -> ToolRegistry:
    return ToolRegistry()


@pytest.fixture
def test_app(auth_config_none, empty_registry) -> TestClient:
    """Minimal FastAPI app with no tools, no auth — for protocol testing."""
    app = FastAPI()
    router = build_router(
        registry=empty_registry,
        auth=AuthMiddleware(auth_config_none),
        gateway_name="test-gateway",
        gateway_version="0.0.1",
    )
    app.include_router(router, prefix="/mcp")
    return TestClient(app)


@pytest.fixture
def test_app_with_auth(auth_config_api_key, empty_registry) -> TestClient:
    """Minimal FastAPI app with API key auth enabled."""
    app = FastAPI()
    router = build_router(
        registry=empty_registry,
        auth=AuthMiddleware(auth_config_api_key),
        gateway_name="test-gateway",
        gateway_version="0.0.1",
    )
    app.include_router(router, prefix="/mcp")
    return TestClient(app, raise_server_exceptions=False)
