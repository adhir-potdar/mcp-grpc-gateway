from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from gateway.auth.middleware import AuthMiddleware
from gateway.grpc_client.client import InvocationError
from gateway.mcp.protocol import (
    CallToolResult,
    Implementation,
    InitializeResult,
    JsonRpcError,
    JsonRpcRequest,
    JsonRpcResponse,
    ServerCapabilities,
    TextContent,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    TOOL_EXEC_ERROR,
    TOOL_NOT_FOUND,
)
from gateway.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

# Headers forwarded from the MCP client to the gRPC backend as metadata
_PASSTHROUGH_HEADERS = frozenset({
    "x-request-id",
    "x-b3-traceid",
    "x-b3-spanid",
    "x-correlation-id",
    "x-forwarded-for",
})


def build_router(
    registry: ToolRegistry,
    auth: AuthMiddleware,
    gateway_name: str,
    gateway_version: str,
) -> APIRouter:
    """
    Build and return the FastAPI router that handles all MCP JSON-RPC traffic.
    """
    router = APIRouter()

    # ── Response helpers ──────────────────────────────────────────────────────

    def _ok(request_id: Any, result: Any) -> JSONResponse:
        body = JsonRpcResponse(id=request_id, result=result).model_dump(exclude_none=True)
        return JSONResponse(body)

    def _error(request_id: Any, code: int, message: str, data: Any = None) -> JSONResponse:
        body = JsonRpcResponse(
            id=request_id,
            error=JsonRpcError(code=code, message=message, data=data),
        ).model_dump(exclude_none=True)
        # JSON-RPC spec: application-level errors still return HTTP 200
        return JSONResponse(body, status_code=200)

    # ── MCP endpoint ──────────────────────────────────────────────────────────

    @router.post("")
    async def mcp_handler(request: Request) -> Response:
        # 1. Authenticate
        try:
            auth.validate(request)
        except Exception as exc:
            return JSONResponse({"detail": str(exc)}, status_code=401)

        # 2. Parse JSON body
        try:
            body = await request.json()
        except Exception:
            return _error(None, PARSE_ERROR, "Parse error: request body is not valid JSON")

        # 3. Validate JSON-RPC envelope
        try:
            rpc = JsonRpcRequest.model_validate(body)
        except Exception as exc:
            return _error(None, PARSE_ERROR, f"Invalid JSON-RPC request: {exc}")

        logger.debug("MCP request: method=%s id=%s", rpc.method, rpc.id)

        # 4. Dispatch by method
        return await _dispatch(rpc, request, registry, gateway_name, gateway_version,
                               _ok, _error)

    # ── Health endpoint ───────────────────────────────────────────────────────
    # (Registered separately in main.py — not here)

    return router


async def _dispatch(
    rpc: JsonRpcRequest,
    request: Request,
    registry: ToolRegistry,
    gateway_name: str,
    gateway_version: str,
    _ok,
    _error,
) -> Response:
    method = rpc.method

    # ── initialize ────────────────────────────────────────────────────────────
    if method == "initialize":
        result = InitializeResult(
            serverInfo=Implementation(name=gateway_name, version=gateway_version),
            capabilities=ServerCapabilities(),
        )
        return _ok(rpc.id, result.model_dump())

    # ── ping ──────────────────────────────────────────────────────────────────
    if method == "ping":
        return _ok(rpc.id, {})

    # ── Client notifications (no id, no response required) ───────────────────
    if method in {"notifications/initialized", "notifications/cancelled"}:
        return Response(status_code=202)

    # ── tools/list ────────────────────────────────────────────────────────────
    if method == "tools/list":
        tools = [t.model_dump() for t in registry.list_tools()]
        return _ok(rpc.id, {"tools": tools})

    # ── tools/call ────────────────────────────────────────────────────────────
    if method == "tools/call":
        return await _handle_tool_call(rpc, request, registry, _ok, _error)

    # ── Unknown method ────────────────────────────────────────────────────────
    return _error(rpc.id, METHOD_NOT_FOUND, f"Method not found: {method}")


async def _handle_tool_call(
    rpc: JsonRpcRequest,
    request: Request,
    registry: ToolRegistry,
    _ok,
    _error,
) -> Response:
    params = rpc.params or {}
    tool_name = params.get("name")
    arguments  = params.get("arguments", {})

    if not tool_name:
        return _error(rpc.id, INVALID_PARAMS, "'name' is required in tools/call params")

    if not isinstance(arguments, dict):
        return _error(rpc.id, INVALID_PARAMS, "'arguments' must be an object")

    entry = registry.get(tool_name)
    if entry is None:
        return _error(rpc.id, TOOL_NOT_FOUND, f"Tool '{tool_name}' not found")

    # Forward trace/correlation headers as gRPC metadata
    grpc_metadata = [
        (h, v)
        for h, v in request.headers.items()
        if h.lower() in _PASSTHROUGH_HEADERS
    ]

    try:
        result_dict = entry.client.invoke(
            service_name=entry.service_name,
            method_name=entry.method_name,
            request_dict=arguments,
            metadata=grpc_metadata,
            timeout=entry.timeout_seconds,
        )
        content = [TextContent(text=json.dumps(result_dict, indent=2)).model_dump()]
        return _ok(rpc.id, CallToolResult(content=content, isError=False).model_dump())

    except InvocationError as exc:
        logger.warning("Tool '%s' invocation error: %s (gRPC code: %s)",
                       tool_name, exc, exc.grpc_code)
        content = [TextContent(text=str(exc)).model_dump()]
        return _ok(rpc.id, CallToolResult(content=content, isError=True).model_dump())

    except Exception as exc:
        logger.exception("Unexpected error calling tool '%s'", tool_name)
        return _error(rpc.id, TOOL_EXEC_ERROR, f"Tool execution failed: {exc}")
