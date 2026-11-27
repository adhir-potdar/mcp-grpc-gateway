from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
import uvicorn
from fastapi import FastAPI

from gateway.auth.middleware import AuthMiddleware
from gateway.config.loader import load_config
from gateway.mcp.router import build_router
from gateway.tools.registry import ToolRegistry

logger = structlog.get_logger(__name__)


def create_app(config_path: str | Path | None = None) -> FastAPI:
    """
    Application factory.
    Call directly (e.g. in tests) or let uvicorn call it via --factory.
    """
    config_path = config_path or os.getenv("GATEWAY_CONFIG", "config/gateway.yaml")
    config = load_config(config_path)

    registry = ToolRegistry()
    auth     = AuthMiddleware(config.auth)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logger.info(
            "Starting MCP gRPC Gateway",
            name=config.gateway_name,
            version=config.gateway_version,
            address=f"{config.server.host}:{config.server.port}",
        )
        registry.load(config)
        logger.info("Gateway ready", tools=len(registry.list_tools()))
        yield
        registry.close()
        logger.info("Gateway shutdown complete")

    app = FastAPI(
        title=config.gateway_name,
        version=config.gateway_version,
        # Disable default docs — this is a machine-to-machine service
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    # MCP JSON-RPC endpoint
    mcp_router = build_router(
        registry=registry,
        auth=auth,
        gateway_name=config.gateway_name,
        gateway_version=config.gateway_version,
    )
    app.include_router(mcp_router, prefix=config.server.mcp_path)

    # Health check — unauthenticated, used by K8s probes
    @app.get(config.server.health_path, tags=["ops"])
    async def health():
        return {
            "status": "ok",
            "gateway": config.gateway_name,
            "version": config.gateway_version,
            "tools": len(registry.list_tools()),
        }

    return app


def main() -> None:
    config_path = os.getenv("GATEWAY_CONFIG", "config/gateway.yaml")
    config      = load_config(config_path)

    _configure_logging(config.server.log_level)

    uvicorn.run(
        "gateway.main:create_app",
        factory=True,
        host=config.server.host,
        port=config.server.port,
        workers=config.server.workers,
        log_level=config.server.log_level.lower(),
        access_log=True,
        loop="uvloop" if _uvloop_available() else "asyncio",
    )


def _uvloop_available() -> bool:
    try:
        import uvloop  # noqa: F401
        return True
    except ImportError:
        return False


def _configure_logging(level: str) -> None:
    is_dev = os.getenv("DEV", "").lower() in {"1", "true", "yes"}
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO))
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.dev.ConsoleRenderer() if is_dev
            else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
    )


if __name__ == "__main__":
    main()
