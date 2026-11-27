"""
MCP Gateway Demo Client
=======================

This script acts as an MCP client and demonstrates the full flow:

  [This script]  →  HTTP / JSON-RPC (MCP)  →  [MCP Gateway]  →  gRPC / Protobuf  →  [BookService]

Key point: this client uses plain HTTP + JSON throughout.
No gRPC, no Protobuf, no compiled stubs — just standard HTTP requests.
The gateway handles all the protocol translation invisibly.

Run (after starting the gRPC server and gateway):
    python examples/mcp_client/demo.py
"""

import json
import sys

import httpx

GATEWAY_URL = "http://localhost:8080/mcp"
API_KEY     = "demo-key-123"

HEADERS = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {API_KEY}",
}

_request_counter = 0


# ── MCP helpers ───────────────────────────────────────────────────────────────

def mcp_request(method: str, params: dict | None = None) -> dict:
    """Send a JSON-RPC 2.0 request to the MCP gateway and return the result."""
    global _request_counter
    _request_counter += 1

    payload = {"jsonrpc": "2.0", "method": method, "id": _request_counter}
    if params:
        payload["params"] = params

    try:
        resp = httpx.post(GATEWAY_URL, json=payload, headers=HEADERS, timeout=30.0)
        resp.raise_for_status()
    except httpx.ConnectError:
        print(f"\n  ERROR: Could not connect to gateway at {GATEWAY_URL}")
        print("  Is the gateway running? Start it with:")
        print("    GATEWAY_CONFIG=examples/gateway_config.yaml python -m gateway.main")
        sys.exit(1)

    body = resp.json()
    if "error" in body:
        code = body["error"]["code"]
        msg  = body["error"]["message"]
        raise RuntimeError(f"MCP error [{code}]: {msg}")

    return body.get("result", {})


def call_tool(tool_name: str, arguments: dict) -> dict:
    """Call an MCP tool (which maps to a gRPC method via the gateway)."""
    result = mcp_request("tools/call", {"name": tool_name, "arguments": arguments})
    if result.get("isError"):
        raise RuntimeError(f"Tool error: {result['content'][0]['text']}")
    return json.loads(result["content"][0]["text"])


def divider(title: str = "") -> None:
    if title:
        print(f"\n{'─' * 60}")
        print(f"  {title}")
        print(f"{'─' * 60}")
    else:
        print(f"\n{'─' * 60}")


# ── Demo ──────────────────────────────────────────────────────────────────────

def main() -> None:
    print("=" * 60)
    print("  MCP Gateway Demo — Book Service")
    print("=" * 60)
    print(f"\n  Gateway :  {GATEWAY_URL}")
    print(f"  Protocol:  MCP / JSON-RPC 2.0 over HTTP")
    print(f"  Backend :  BookService (gRPC on localhost:50055)")
    print(f"\n  The client speaks HTTP. The backend speaks gRPC.")
    print(f"  The gateway translates between them.")

    # ── Step 1: Handshake ──────────────────────────────────────────────────────
    divider("Step 1 — Initialize MCP session")
    print("\n  Sending:  initialize")
    info = mcp_request("initialize")
    print(f"  Gateway:  {info['serverInfo']['name']} v{info['serverInfo']['version']}")
    print(f"  Protocol: {info['protocolVersion']}")
    print(f"  Status:   Connected ✓")

    # ── Step 2: Discover available tools ──────────────────────────────────────
    divider("Step 2 — Discover available tools  (tools/list)")
    print("\n  Sending:  tools/list")
    print("  Gateway returns JSON Schemas built from gRPC reflection:")
    result = mcp_request("tools/list")
    for tool in result.get("tools", []):
        print(f"\n  Tool: {tool['name']}")
        print(f"    {tool['description'].strip()}")
        props = tool.get("inputSchema", {}).get("properties", {})
        if props:
            print(f"    Inputs: {', '.join(props.keys())}")

    # ── Step 3: Search books ───────────────────────────────────────────────────
    divider("Step 3 — Search for 'data' books  →  BookService/SearchBooks [gRPC]")
    print("\n  Sending:  tools/call  →  search_books")
    print("  Gateway:  translates to gRPC SearchBooks(query='data', limit=5)")
    print()

    books_result = call_tool("search_books", {"query": "data", "limit": 5})
    print(f"  Results: {books_result['total_count']} matches found\n")
    for book in books_result.get("books", []):
        stars = "★" * round(book["rating"]) + "☆" * (5 - round(book["rating"]))
        print(f"  [{book['book_id']}] {book['title']}")
        print(f"       by {book['author']}  |  {book['category']}  |  {stars} {book['rating']}")

    # ── Step 4: Get a specific book ────────────────────────────────────────────
    first_id = books_result["books"][0]["book_id"] if books_result.get("books") else "1"
    divider(f"Step 4 — Get book details (ID={first_id})  →  BookService/GetBook [gRPC]")
    print(f"\n  Sending:  tools/call  →  get_book")
    print(f"  Gateway:  translates to gRPC GetBook(book_id='{first_id}')")
    print()

    book = call_tool("get_book", {"book_id": first_id})
    print(f"  Title:       {book.get('title')}")
    print(f"  Author:      {book.get('author')}")
    print(f"  Category:    {book.get('category')}")
    print(f"  Rating:      {book.get('rating')} / 5")
    print(f"  Year:        {book.get('year')}")
    print(f"  Description: {book.get('description', '')[:100]}...")

    # ── Step 5: Filter by category ─────────────────────────────────────────────
    divider("Step 5 — Filter by category 'AI'  →  BookService/SearchBooks [gRPC]")
    print("\n  Sending:  tools/call  →  search_books  (category filter)")
    print("  Gateway:  translates to gRPC SearchBooks(query='', category='AI')")
    print()

    ai_books = call_tool("search_books", {"query": "", "category": "AI", "limit": 10})
    print(f"  AI books in catalogue ({ai_books['total_count']} found):\n")
    for book in ai_books.get("books", []):
        print(f"  • {book['title']} ({book['year']})")

    # ── Step 6: List categories ────────────────────────────────────────────────
    divider("Step 6 — List all categories  →  BookService/ListCategories [gRPC]")
    print("\n  Sending:  tools/call  →  list_categories")
    print("  Gateway:  translates to gRPC ListCategories()")
    print()

    cats = call_tool("list_categories", {})
    print(f"  Categories: {', '.join(cats.get('categories', []))}")

    # ── Summary ────────────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("  Demo complete.")
    print()
    print("  What just happened:")
    print("  • This client sent plain HTTP POST requests (JSON-RPC)")
    print("  • The gateway received them as MCP tool calls")
    print("  • The gateway called BookService via gRPC / Protobuf")
    print("  • Responses came back as plain JSON — no gRPC in this client")
    print()
    print("  The gRPC service was not modified.")
    print("  The MCP client needed no Protobuf stubs.")
    print("  The gateway did all the translation.")
    print("=" * 60)


if __name__ == "__main__":
    main()
