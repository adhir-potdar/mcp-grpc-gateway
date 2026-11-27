# MCP gRPC Gateway

Exposes existing gRPC microservices as MCP (Model Context Protocol) tools — without modifying the services.

External AI clients (IDEs, LLM orchestrators, agentic runtimes) connect via standard MCP over HTTP. The gateway translates each tool call into a gRPC call to the target backend service using server reflection — no compiled proto stubs required.

```
MCP Clients  →  [MCP / JSON-RPC]  →  Gateway  →  [gRPC / Protobuf]  →  Your Services
```

---

## End-to-End Example

The [`examples/`](examples/) folder contains a fully working demo with a sample gRPC service, gateway config, and MCP client — all wired together and tested. Start there to see the gateway in action before configuring it for your own services.

See [`examples/README.md`](examples/README.md) for step-by-step instructions.

---

## Requirements

- Python 3.11+
- gRPC server reflection enabled on all backend services
- Backend services reachable from the gateway host/pod

---

## Quick Start

```bash
# 1. Install dependencies
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Configure your services
cp config/gateway.yaml config/local.yaml
# Edit config/local.yaml — add your gRPC service addresses and tool definitions

# 3. Set your API key
export GATEWAY_API_KEY="your-secret-key"
export GATEWAY_CONFIG="config/local.yaml"

# 4. Run (development mode with pretty logs)
export DEV=true
python -m gateway.main
```

Gateway is now available at `http://localhost:8080/mcp`.

---

## Configuration

All configuration lives in `gateway.yaml`. Key sections:

### `server`
```yaml
server:
  host: 0.0.0.0
  port: 8080
  workers: 2
  log_level: INFO
  mcp_path: /mcp
  health_path: /health
```

### `auth`
```yaml
auth:
  mode: api_key          # none | api_key | jwt
  api_keys:
    - "${GATEWAY_API_KEY}"   # resolved from environment
```

### `services`
```yaml
services:
  - name: search
    address: "search-svc:50051"
    tls: false
    tools:
      - grpc_method: "search.SearchService/Search"
        tool_name: "search_documents"
        description: "Search the document corpus"
        timeout_seconds: 15.0
```

**Auto-discovery:** Omit `tools` to auto-discover all gRPC methods via server reflection:
```yaml
  - name: inventory
    address: "inventory-svc:50051"
    tls: false
    # no tools: key → all methods discovered automatically
```

---

## Project Structure

```
mcp-grpc-gateway/
├── examples/                 # ← start here — fully working end-to-end demo
│   ├── README.md             #   step-by-step instructions
│   ├── book_service/         #   sample gRPC service (server + proto + stubs)
│   ├── gateway_config.yaml   #   gateway config for the demo
│   └── mcp_client/           #   MCP client demo (plain HTTP, no gRPC)
├── config/
│   └── gateway.yaml          # service registry and gateway settings
├── gateway/
│   ├── main.py               # FastAPI app factory + entrypoint
│   ├── config/
│   │   └── loader.py         # Pydantic config models + YAML loader
│   ├── mcp/
│   │   ├── protocol.py       # MCP / JSON-RPC 2.0 Pydantic models
│   │   └── router.py         # MCP HTTP endpoint + method dispatcher
│   ├── grpc_client/
│   │   ├── client.py         # DynamicGrpcClient — reflection + invocation
│   │   └── schema.py         # Protobuf descriptor → JSON Schema
│   ├── auth/
│   │   └── middleware.py     # API key + JWT validation
│   └── tools/
│       └── registry.py       # ToolRegistry — maps tool names to gRPC methods
├── tests/
│   ├── conftest.py
│   ├── test_protocol.py      # MCP JSON-RPC protocol tests
│   └── test_schema.py        # Proto → JSON Schema conversion tests
├── docker/
│   ├── Dockerfile
│   └── docker-compose.yml
└── k8s/
    ├── configmap.yaml        # Gateway config as K8s ConfigMap
    ├── deployment.yaml       # Deployment + Secret template
    └── service.yaml          # Service + Ingress
```

---

## MCP Protocol

The gateway implements [MCP Streamable HTTP transport](https://spec.modelcontextprotocol.io):

| Method | Description |
|---|---|
| `initialize` | Handshake — returns gateway name, version, capabilities |
| `ping` | Liveness check |
| `tools/list` | Returns all registered tools with JSON Schema inputs |
| `tools/call` | Invokes a tool → calls the mapped gRPC method |

**Example — list tools:**
```bash
curl -s -X POST http://localhost:8080/mcp \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your-secret-key" \
  -d '{"jsonrpc":"2.0","method":"tools/list","id":1}' | jq .
```

**Example — call a tool:**
```bash
curl -s -X POST http://localhost:8080/mcp \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your-secret-key" \
  -d '{
    "jsonrpc": "2.0",
    "method": "tools/call",
    "id": 2,
    "params": {
      "name": "search_documents",
      "arguments": {"query": "enterprise AI agents", "limit": 5}
    }
  }' | jq .
```

---

## Running Tests

```bash
pytest tests/ -v
```

---

## Docker

```bash
# Build
docker build -f docker/Dockerfile -t mcp-grpc-gateway:latest .

# Run (replace with real service images in docker-compose.yml)
GATEWAY_API_KEY=your-key docker-compose -f docker/docker-compose.yml up
```

---

## Kubernetes

```bash
# 1. Create the API key secret
kubectl create secret generic mcp-gateway-secrets \
  --from-literal=api-key="your-secret-key"

# 2. Apply config, deployment, and service
kubectl apply -f k8s/configmap.yaml
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml

# 3. Update configmap with your real gRPC service addresses
kubectl edit configmap mcp-gateway-config
```

> **Note:** Kubernetes is one deployment option. The gateway runs equally well on bare-metal, VMs, Docker Compose, or any cloud container service. Only the config file addresses change.

---

## Enabling gRPC Server Reflection on Your Services

The gateway requires gRPC server reflection to be enabled on each backend service. This is a one-line addition:

**Go:**
```go
import "google.golang.org/grpc/reflection"
reflection.Register(grpcServer)
```

**Python:**
```python
from grpc_reflection.v1alpha import reflection
from grpc_reflection.v1alpha.reflection_pb2 import SERVICE_NAME
reflection.enable_server_reflection([SERVICE_NAME, ...], server)
```

**Java:**
```java
// Add grpc-services dependency, then:
ProtoReflectionService.newInstance()
```

---

## Authorization

The gateway handles authentication (validating who the caller is) out of the box. Authorization — controlling which callers can invoke which tools, with what arguments, and what data they are permitted to see — requires additional design decisions specific to your environment.

See [`docs/authorization.md`](docs/authorization.md) for a full explanation of:
- How authentication works in the gateway today
- The authorization gap and why it matters
- Two approaches: gateway-native policy vs. delegating to an existing authorization layer (OPA, IAM)
- Three levels: tool-level ACLs, parameter constraints, response field filtering

---

## Security Notes

- Never set `auth.mode: none` in production
- Rotate API keys via environment variable — no restart required (re-deploy pod)
- For regulated environments, use `auth.mode: jwt` with short-lived tokens
- TLS is configured per-service in `gateway.yaml` — use `tls: true` with internal service mesh or when crossing network boundaries
- The gateway never logs request payloads at INFO level — only method names and tool names
