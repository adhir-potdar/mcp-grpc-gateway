"""
Book gRPC Service — sample backend for the MCP Gateway demo.

This is a plain gRPC service. It knows nothing about MCP.
The gateway adapts it for MCP clients without any changes here.

Run:
    python examples/book_service/server.py
"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from concurrent import futures

import grpc
from grpc_reflection.v1alpha import reflection

import book_pb2
import book_pb2_grpc


# ── Sample data ───────────────────────────────────────────────────────────────

BOOKS = [
    book_pb2.Book(
        book_id="1",
        title="Designing Data-Intensive Applications",
        author="Martin Kleppmann",
        category="Engineering",
        rating=4.9,
        year=2017,
        description="A deep dive into the systems behind modern data-intensive applications. "
                    "Covers distributed databases, stream processing, and data reliability.",
    ),
    book_pb2.Book(
        book_id="2",
        title="The Pragmatic Programmer",
        author="David Thomas, Andrew Hunt",
        category="Engineering",
        rating=4.8,
        year=2019,
        description="Timeless advice on writing better software. Covers career development, "
                    "code quality, and building robust systems.",
    ),
    book_pb2.Book(
        book_id="3",
        title="Deep Learning",
        author="Ian Goodfellow, Yoshua Bengio, Aaron Courville",
        category="AI",
        rating=4.7,
        year=2016,
        description="The definitive textbook on deep learning. Covers neural networks, "
                    "optimization, convolutional networks, and sequence models.",
    ),
    book_pb2.Book(
        book_id="4",
        title="Attention Is All You Need",
        author="Vaswani et al.",
        category="AI",
        rating=4.9,
        year=2017,
        description="The original Transformer paper. Introduced self-attention mechanisms "
                    "that underpin GPT, BERT, and all modern LLMs.",
    ),
    book_pb2.Book(
        book_id="5",
        title="Building Microservices",
        author="Sam Newman",
        category="Architecture",
        rating=4.6,
        year=2021,
        description="Practical guide to designing, building, and deploying microservices. "
                    "Covers service decomposition, APIs, deployment, and security.",
    ),
    book_pb2.Book(
        book_id="6",
        title="gRPC: Up and Running",
        author="Kasun Indrasiri, Danesh Kuruppu",
        category="Engineering",
        rating=4.5,
        year=2020,
        description="Hands-on guide to building production gRPC services. "
                    "Covers protocol buffers, streaming, deadlines, and interceptors.",
    ),
    book_pb2.Book(
        book_id="7",
        title="Site Reliability Engineering",
        author="Niall Richard Murphy et al.",
        category="Operations",
        rating=4.7,
        year=2016,
        description="How Google runs production systems. Covers SLOs, error budgets, "
                    "toil reduction, and incident management.",
    ),
]


# ── Service implementation ────────────────────────────────────────────────────

class BookServiceServicer(book_pb2_grpc.BookServiceServicer):

    def SearchBooks(self, request, context):
        query    = (request.query or "").lower().strip()
        limit    = request.limit if request.limit > 0 else 10
        category = (request.category or "").lower().strip()

        matches = []
        for book in BOOKS:
            # Category filter
            if category and book.category.lower() != category:
                continue
            # Keyword search across title, author, description
            searchable = f"{book.title} {book.author} {book.description}".lower()
            if not query or query in searchable:
                matches.append(book)

        return book_pb2.SearchBooksResponse(
            books=matches[:limit],
            total_count=len(matches),
        )

    def GetBook(self, request, context):
        for book in BOOKS:
            if book.book_id == request.book_id:
                return book
        context.set_code(grpc.StatusCode.NOT_FOUND)
        context.set_details(f"Book '{request.book_id}' not found")
        return book_pb2.Book()

    def ListCategories(self, request, context):
        categories = sorted({book.category for book in BOOKS})
        return book_pb2.ListCategoriesResponse(categories=categories)


# ── Server startup ────────────────────────────────────────────────────────────

def serve(port: int = 50055) -> None:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))

    book_pb2_grpc.add_BookServiceServicer_to_server(BookServiceServicer(), server)

    # !! IMPORTANT: gRPC server reflection must be enabled.
    # The MCP gateway uses reflection to discover methods and build
    # JSON Schemas automatically — no proto files needed in the gateway.
    service_names = (
        book_pb2.DESCRIPTOR.services_by_name["BookService"].full_name,
        reflection.SERVICE_NAME,
    )
    reflection.enable_server_reflection(service_names, server)

    address = f"[::]:{port}"
    server.add_insecure_port(address)
    server.start()
    print(f"BookService gRPC server listening on port {port}")
    print(f"gRPC reflection: ENABLED  (required by MCP gateway)")
    print(f"Methods: SearchBooks · GetBook · ListCategories")
    print(f"\nPress Ctrl+C to stop.\n")
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
