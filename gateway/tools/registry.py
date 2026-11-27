from __future__ import annotations

import logging
from dataclasses import dataclass

from gateway.config.loader import GatewayConfig, ToolConfig
from gateway.grpc_client.client import DynamicGrpcClient, ReflectionError
from gateway.grpc_client.schema import descriptor_to_json_schema
from gateway.mcp.protocol import Tool, ToolInputSchema

logger = logging.getLogger(__name__)

# gRPC reflection service — always skip during auto-discovery
_REFLECTION_SERVICE = "grpc.reflection.v1alpha.ServerReflection"


@dataclass
class ToolEntry:
    tool: Tool
    client: DynamicGrpcClient
    service_name: str
    method_name: str
    timeout_seconds: float


class ToolRegistry:
    """
    Maps MCP tool names to gRPC service methods.

    On startup, for each configured service:
    - If explicit tools are listed → registers exactly those methods
    - If no tools listed → auto-discovers all methods via gRPC server reflection

    JSON Schema for each tool's input is built from the service's protobuf
    descriptors via the reflection API — no compiled stubs required.
    """

    def __init__(self) -> None:
        self._tools: dict[str, ToolEntry] = {}
        self._clients: dict[str, DynamicGrpcClient] = {}

    def load(self, config: GatewayConfig) -> None:
        for svc_cfg in config.services:
            client = DynamicGrpcClient(
                name=svc_cfg.name,
                address=svc_cfg.address,
                tls=svc_cfg.tls,
                tls_ca_cert_path=svc_cfg.tls_ca_cert,
                max_retries=svc_cfg.max_retries,
            )
            self._clients[svc_cfg.name] = client

            if svc_cfg.tools:
                for tool_cfg in svc_cfg.tools:
                    self._register_tool(client, tool_cfg)
            else:
                self._auto_discover(client)

        logger.info("Tool registry loaded — %d tools registered", len(self._tools))

    def _register_tool(self, client: DynamicGrpcClient, tool_cfg: ToolConfig) -> None:
        try:
            service_name, method_name = tool_cfg.grpc_method.split("/", 1)
        except ValueError:
            logger.error(
                "Invalid grpc_method '%s' — expected 'ServiceName/MethodName'",
                tool_cfg.grpc_method,
            )
            return

        # Build JSON Schema from proto descriptors via reflection
        try:
            input_desc = client.get_method_input_descriptor(service_name, method_name)
            schema = descriptor_to_json_schema(input_desc)
        except ReflectionError as e:
            logger.warning(
                "Could not build schema for %s via reflection: %s — using empty schema",
                tool_cfg.grpc_method, e,
            )
            schema = {"type": "object", "properties": {}}
        except Exception as e:
            logger.warning("Unexpected error building schema for %s: %s", tool_cfg.grpc_method, e)
            schema = {"type": "object", "properties": {}}

        tool = Tool(
            name=tool_cfg.tool_name,
            description=tool_cfg.description,
            inputSchema=ToolInputSchema(
                properties=schema.get("properties", {}),
                required=schema.get("required", []),
            ),
        )
        self._tools[tool_cfg.tool_name] = ToolEntry(
            tool=tool,
            client=client,
            service_name=service_name,
            method_name=method_name,
            timeout_seconds=tool_cfg.timeout_seconds,
        )
        logger.debug("Registered tool '%s' → %s/%s", tool_cfg.tool_name, service_name, method_name)

    def _auto_discover(self, client: DynamicGrpcClient) -> None:
        """Discover all methods on a service via gRPC reflection and register each as a tool."""
        try:
            service_names = client.discover_services()
        except ReflectionError as e:
            logger.error(
                "Auto-discovery failed for service '%s' at %s: %s",
                client.name, client.address, e,
            )
            return

        for svc_name in service_names:
            if svc_name == _REFLECTION_SERVICE:
                continue
            try:
                # Load descriptors for the service
                client._load_file_descriptors_for_symbol(svc_name)
                svc_desc = client._pool.FindServiceByName(svc_name)
                for method_desc in svc_desc.methods:
                    tool_name = f"{client.name}__{method_desc.name.lower()}"
                    tool_cfg = ToolConfig(
                        grpc_method=f"{svc_name}/{method_desc.name}",
                        tool_name=tool_name,
                        description=f"{svc_name}/{method_desc.name}",
                    )
                    self._register_tool(client, tool_cfg)
            except Exception as e:
                logger.warning(
                    "Failed to auto-register methods for %s on %s: %s",
                    svc_name, client.address, e,
                )

    def list_tools(self) -> list[Tool]:
        return [entry.tool for entry in self._tools.values()]

    def get(self, name: str) -> ToolEntry | None:
        return self._tools.get(name)

    def close(self) -> None:
        for client in self._clients.values():
            try:
                client.close()
            except Exception as e:
                logger.warning("Error closing client '%s': %s", client.name, e)
