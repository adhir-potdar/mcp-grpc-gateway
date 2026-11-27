from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


class ToolConfig(BaseModel):
    grpc_method: str           # "package.ServiceName/MethodName"
    tool_name: str
    description: str
    timeout_seconds: float = 30.0


class ServiceConfig(BaseModel):
    name: str
    address: str               # host:port
    tls: bool = False
    tls_ca_cert: str | None = None
    max_retries: int = 3
    tools: list[ToolConfig] = Field(default_factory=list)
    # Empty tools list → auto-discover all methods via gRPC reflection


class AuthConfig(BaseModel):
    mode: Literal["none", "api_key", "jwt"] = "api_key"
    api_keys: list[str] = Field(default_factory=list)
    jwt_secret: str | None = None
    jwt_algorithm: str = "HS256"
    jwt_audience: str | None = None


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8080
    workers: int = 1
    log_level: str = "INFO"
    mcp_path: str = "/mcp"
    health_path: str = "/health"


class GatewayConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    services: list[ServiceConfig] = Field(default_factory=list)
    gateway_name: str = "mcp-grpc-gateway"
    gateway_version: str = "1.0.0"


def load_config(path: str | Path) -> GatewayConfig:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with open(path) as f:
        raw = yaml.safe_load(f)
    return GatewayConfig.model_validate(raw or {})
