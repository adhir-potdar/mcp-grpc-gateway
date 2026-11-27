# MCP Gateway — Book Service Demo

This example demonstrates the full gateway flow end-to-end using a simple book catalogue service.

```
[MCP Client / demo.py]
   │  HTTP POST  (JSON-RPC / MCP protocol)
   ▼
[MCP Gateway]
   │  gRPC call  (Protobuf over HTTP/2)
   ▼
[BookService / server.py]
   − SearchBooks
   − GetBook
   − ListCategories
```

**The MCP client uses plain HTTP + JSON throughout — no gRPC, no Protobuf.**
**The gRPC server is not modified in any way.**
**The gateway does all the translation.**

---

## What's in This Example

```
examples/
├── book_service/
│   ├── book.proto            ← gRPC service definition
│   ├── book_pb2.py           ← generated Protobuf stubs (pre-built)
│   ├── book_pb2_grpc.py      ← generated gRPC stubs (pre-built)
│   └── server.py             ← the gRPC server (plain gRPC, no MCP)
├── gateway_config.yaml       ← gateway config pointing to the book service
└── mcp_client/
    └── demo.py               ← MCP client showing the full flow
```

---

## Running the Demo

You need **three terminal windows** — one for each component.

### Terminal 1 — Start the gRPC Book Service

```bash
cd /path/to/mcp-grpc-gateway

# Activate the virtual environment
source .venv/bin/activate   # or: .venv/bin/python

# Start the gRPC server (runs on port 50055)
python examples/book_service/server.py
```

Expected output:
```
BookService gRPC server listening on port 50055
gRPC reflection: ENABLED  (required by MCP gateway)
Methods: SearchBooks · GetBook · ListCategories
```

---

### Terminal 2 — Start the MCP Gateway

```bash
cd /path/to/mcp-grpc-gateway
source .venv/bin/activate

# Point gateway at the example config
export GATEWAY_CONFIG=examples/gateway_config.yaml
export DEV=true   # pretty console logs

python -m gateway.main
```

Expected output:
```
Starting MCP gRPC Gateway  name=book-demo-gateway  version=1.0.0
Gateway ready  tools=3
```

The gateway has:
1. Connected to the gRPC server
2. Called gRPC server reflection to discover `SearchBooks`, `GetBook`, `ListCategories`
3. Built JSON Schemas for each method's input automatically
4. Registered them as MCP tools

---

### Terminal 3 — Run the MCP Client Demo

```bash
cd /path/to/mcp-grpc-gateway
source .venv/bin/activate

python examples/mcp_client/demo.py
```

Expected output:
```
============================================================
  MCP Gateway Demo — Book Service
============================================================

  Gateway :  http://localhost:8080/mcp
  Protocol:  MCP / JSON-RPC 2.0 over HTTP
  Backend :  BookService (gRPC on localhost:50055)

  The client speaks HTTP. The backend speaks gRPC.
  The gateway translates between them.

────────────────────────────────────────────────────────────
  Step 1 — Initialize MCP session
────────────────────────────────────────────────────────────

  Sending:  initialize
  Gateway:  book-demo-gateway v1.0.0
  Protocol: 2024-11-05
  Status:   Connected ✓

────────────────────────────────────────────────────────────
  Step 2 — Discover available tools  (tools/list)
────────────────────────────────────────────────────────────

  Sending:  tools/list
  Gateway returns JSON Schemas built from gRPC reflection:

  Tool: search_books
    Search the book catalogue by keyword.
    Inputs: query, limit, category

  Tool: get_book
    Retrieve full details for a single book by its ID.
    Inputs: book_id

  Tool: list_categories
    List all available book categories in the catalogue.

... (search, get, filter, list steps follow)

============================================================
  Demo complete.

  What just happened:
  • This client sent plain HTTP POST requests (JSON-RPC)
  • The gateway received them as MCP tool calls
  • The gateway called BookService via gRPC / Protobuf
  • Responses came back as plain JSON — no gRPC in this client

  The gRPC service was not modified.
  The MCP client needed no Protobuf stubs.
  The gateway did all the translation.
============================================================
```

---

## What Each Component Does

### `book_service/server.py` — the gRPC service

A standard gRPC server in Python. It:
- Implements `SearchBooks`, `GetBook`, and `ListCategories`
- Serves an in-memory catalogue of 7 books
- Enables gRPC server reflection (the one line the gateway requires)
- Has no awareness of MCP, HTTP, or JSON

### `gateway_config.yaml` — the bridge configuration

Tells the gateway:
- Where the gRPC service lives (`localhost:50055`)
- Which gRPC methods to expose as MCP tools
- What to name each tool and how to describe it

The gateway reads this at startup, connects to the gRPC service, calls reflection, and builds JSON Schemas for the tool inputs automatically.

### `mcp_client/demo.py` — the MCP client

A plain Python HTTP client that:
- Calls `initialize` to handshake with the gateway
- Calls `tools/list` to discover available tools and their input schemas
- Calls `tools/call` to invoke each tool — which the gateway translates to gRPC
- Prints results as plain JSON

**No gRPC dependency. No Protobuf import. No compiled stubs.**

---

## Regenerating Proto Stubs

The stubs (`book_pb2.py`, `book_pb2_grpc.py`) are pre-generated and included.
To regenerate from `book.proto` after changes:

```bash
pip install grpcio-tools

python -m grpc_tools.protoc \
  -I examples/book_service \
  --python_out=examples/book_service \
  --grpc_python_out=examples/book_service \
  examples/book_service/book.proto
```

Note: stubs are only needed for the **gRPC server**. The gateway and MCP client
do not use them.
