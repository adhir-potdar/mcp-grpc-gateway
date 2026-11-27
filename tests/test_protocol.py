"""
Tests for MCP JSON-RPC protocol handling.
Verifies correct responses to initialize, ping, tools/list, and error cases.
No real gRPC services are needed.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def _post(client: TestClient, method: str, params: dict | None = None, req_id=1):
    return client.post("/mcp", json={
        "jsonrpc": "2.0",
        "method": method,
        "id": req_id,
        **({"params": params} if params else {}),
    })


class TestInitialize:
    def test_returns_server_info(self, test_app):
        resp = _post(test_app, "initialize")
        assert resp.status_code == 200
        body = resp.json()
        assert body["jsonrpc"] == "2.0"
        assert body["id"] == 1
        result = body["result"]
        assert result["serverInfo"]["name"] == "test-gateway"
        assert result["serverInfo"]["version"] == "0.0.1"
        assert "protocolVersion" in result
        assert "capabilities" in result

    def test_id_is_echoed(self, test_app):
        resp = _post(test_app, "initialize", req_id="req-abc")
        assert resp.json()["id"] == "req-abc"


class TestPing:
    def test_ping_returns_empty_result(self, test_app):
        resp = _post(test_app, "ping")
        assert resp.status_code == 200
        body = resp.json()
        assert body["result"] == {}
        assert "error" not in body


class TestToolsList:
    def test_empty_registry_returns_empty_list(self, test_app):
        resp = _post(test_app, "tools/list")
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["tools"] == []


class TestNotifications:
    def test_initialized_notification_returns_202(self, test_app):
        resp = test_app.post("/mcp", json={
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            # No id — this is a notification
        })
        assert resp.status_code == 202


class TestErrorCases:
    def test_invalid_json_returns_parse_error(self, test_app):
        resp = test_app.post(
            "/mcp",
            content=b"not json at all",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["error"]["code"] == -32700

    def test_unknown_method_returns_method_not_found(self, test_app):
        resp = _post(test_app, "unknown/method")
        assert resp.status_code == 200
        body = resp.json()
        assert body["error"]["code"] == -32601

    def test_tool_not_found_returns_error(self, test_app):
        resp = _post(test_app, "tools/call", params={"name": "nonexistent_tool", "arguments": {}})
        assert resp.status_code == 200
        body = resp.json()
        assert body["error"]["code"] == -32001  # TOOL_NOT_FOUND

    def test_tools_call_missing_name_returns_invalid_params(self, test_app):
        resp = _post(test_app, "tools/call", params={"arguments": {}})
        assert resp.status_code == 200
        body = resp.json()
        assert body["error"]["code"] == -32602  # INVALID_PARAMS


class TestAuth:
    def test_missing_api_key_returns_401(self, test_app_with_auth):
        resp = test_app_with_auth.post("/mcp", json={
            "jsonrpc": "2.0",
            "method": "ping",
            "id": 1,
        })
        assert resp.status_code == 401

    def test_wrong_api_key_returns_401(self, test_app_with_auth):
        resp = test_app_with_auth.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "ping", "id": 1},
            headers={"Authorization": "Bearer wrong-key"},
        )
        assert resp.status_code == 401

    def test_correct_api_key_via_bearer(self, test_app_with_auth):
        resp = test_app_with_auth.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "ping", "id": 1},
            headers={"Authorization": "Bearer test-secret-key-123"},
        )
        assert resp.status_code == 200
        assert resp.json()["result"] == {}

    def test_correct_api_key_via_x_api_key_header(self, test_app_with_auth):
        resp = test_app_with_auth.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "ping", "id": 1},
            headers={"X-Api-Key": "test-secret-key-123"},
        )
        assert resp.status_code == 200
