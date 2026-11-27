# ── Build stage ───────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# Install build dependencies for grpcio (C extension)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── Runtime stage ─────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

WORKDIR /app

# Copy installed packages from build stage
COPY --from=builder /install /usr/local

# Copy application source
COPY gateway/ ./gateway/
COPY config/  ./config/

# Non-root user for security
RUN useradd --system --no-create-home --shell /bin/false gateway
USER gateway

EXPOSE 8080

# K8s liveness / readiness probe target
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')" \
    || exit 1

ENV GATEWAY_CONFIG=/app/config/gateway.yaml

CMD ["python", "-m", "gateway.main"]
