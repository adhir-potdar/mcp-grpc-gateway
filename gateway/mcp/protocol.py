from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


# ── JSON-RPC 2.0 ──────────────────────────────────────────────────────────────

class JsonRpcRequest(BaseModel):
    jsonrpc: Literal["2.0"] = "2.0"
    method: str
    id: str | int | None = None
    params: dict[str, Any] | None = None


class JsonRpcError(BaseModel):
    code: int
    message: str
    data: Any = None


class JsonRpcResponse(BaseModel):
    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int | None
    result: Any = None
    error: JsonRpcError | None = None


# ── MCP Types ─────────────────────────────────────────────────────────────────

class Implementation(BaseModel):
    name: str
    version: str


class ServerCapabilities(BaseModel):
    tools: dict[str, Any] = Field(default_factory=lambda: {"listChanged": False})


class InitializeResult(BaseModel):
    protocolVersion: str = "2024-11-05"
    capabilities: ServerCapabilities = Field(default_factory=ServerCapabilities)
    serverInfo: Implementation


class ToolInputSchema(BaseModel):
    type: Literal["object"] = "object"
    properties: dict[str, Any] = Field(default_factory=dict)
    required: list[str] = Field(default_factory=list)


class Tool(BaseModel):
    name: str
    description: str
    inputSchema: ToolInputSchema


class TextContent(BaseModel):
    type: Literal["text"] = "text"
    text: str


class CallToolResult(BaseModel):
    content: list[dict]
    isError: bool = False


# ── Error codes ───────────────────────────────────────────────────────────────

PARSE_ERROR      = -32700
INVALID_REQUEST  = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS   = -32602
INTERNAL_ERROR   = -32603

# MCP-specific application errors
TOOL_NOT_FOUND   = -32001
TOOL_EXEC_ERROR  = -32002
