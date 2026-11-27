from __future__ import annotations

import logging
import threading
from typing import Any, Generator

import grpc
from grpc_reflection.v1alpha import reflection_pb2, reflection_pb2_grpc
from google.protobuf import descriptor_pb2, descriptor_pool
from google.protobuf.json_format import MessageToDict, ParseDict, ParseError

# protobuf 5.x replaced MessageFactory.GetPrototype with GetMessageClass
try:
    from google.protobuf.message_factory import GetMessageClass as _get_msg_class
except ImportError:
    from google.protobuf import message_factory as _mf
    _legacy_factory = _mf.MessageFactory()
    _get_msg_class = _legacy_factory.GetPrototype

logger = logging.getLogger(__name__)

# gRPC channel options tuned for long-lived enterprise connections
_CHANNEL_OPTIONS = [
    ("grpc.max_receive_message_length", 64 * 1024 * 1024),   # 64 MB
    ("grpc.max_send_message_length",    64 * 1024 * 1024),   # 64 MB
    ("grpc.keepalive_time_ms",          30_000),              # ping every 30s
    ("grpc.keepalive_timeout_ms",        5_000),              # wait 5s for pong
    ("grpc.keepalive_permit_without_calls", True),
    ("grpc.http2.min_time_between_pings_ms", 10_000),
    ("grpc.http2.max_pings_without_data",    0),
]


class ReflectionError(Exception):
    """Raised when gRPC server reflection fails."""


class InvocationError(Exception):
    """Raised when a gRPC method invocation fails."""

    def __init__(self, message: str, grpc_code: grpc.StatusCode | None = None):
        super().__init__(message)
        self.grpc_code = grpc_code


class DynamicGrpcClient:
    """
    gRPC client that uses server reflection to discover and invoke any
    gRPC method without pre-compiled proto stubs.

    Usage:
        client = DynamicGrpcClient("search-svc:50051")
        result = client.invoke("search.SearchService", "Search", {"query": "hello"})
        client.close()

    Or as a context manager:
        with DynamicGrpcClient("search-svc:50051") as client:
            result = client.invoke(...)
    """

    def __init__(
        self,
        name: str,
        address: str,
        tls: bool = False,
        tls_ca_cert_path: str | None = None,
        max_retries: int = 3,
        default_timeout: float = 30.0,
    ):
        self.name = name
        self.address = address
        self.default_timeout = default_timeout
        self.max_retries = max_retries

        self._lock = threading.Lock()
        self._pool = descriptor_pool.DescriptorPool()
        self._method_cache: dict[str, tuple] = {}

        credentials = _build_credentials(tls, tls_ca_cert_path)
        if credentials:
            self._channel = grpc.secure_channel(address, credentials, options=_CHANNEL_OPTIONS)
        else:
            self._channel = grpc.insecure_channel(address, options=_CHANNEL_OPTIONS)

        self._reflection_stub = reflection_pb2_grpc.ServerReflectionStub(self._channel)
        logger.info("DynamicGrpcClient created: name=%s address=%s tls=%s", name, address, tls)

    # ── Reflection helpers ────────────────────────────────────────────────────

    def _reflection_call(
        self, request: reflection_pb2.ServerReflectionRequest
    ) -> reflection_pb2.ServerReflectionResponse:
        try:
            responses = self._reflection_stub.ServerReflectionInfo(
                iter([request]), timeout=10.0
            )
            for resp in responses:
                if resp.HasField("error_response"):
                    raise ReflectionError(
                        f"Reflection error {resp.error_response.error_code}: "
                        f"{resp.error_response.error_message}"
                    )
                return resp
        except grpc.RpcError as e:
            raise ReflectionError(
                f"Reflection RPC to {self.address} failed [{e.code()}]: {e.details()}"
            ) from e
        raise ReflectionError(f"No response from reflection server at {self.address}")

    def discover_services(self) -> list[str]:
        """Return names of all gRPC services exposed by the server."""
        req = reflection_pb2.ServerReflectionRequest(list_services="")
        resp = self._reflection_call(req)
        services = [s.name for s in resp.list_services_response.service]
        logger.info("Discovered %d services on %s: %s", len(services), self.address, services)
        return services

    def _load_file_descriptors_for_symbol(self, symbol: str) -> None:
        """
        Fetch and register all FileDescriptorProtos needed to describe `symbol`.
        Safe to call multiple times — duplicates are ignored.
        """
        req = reflection_pb2.ServerReflectionRequest(file_containing_symbol=symbol)
        resp = self._reflection_call(req)
        for fd_bytes in resp.file_descriptor_response.file_descriptor_proto:
            fd_proto = descriptor_pb2.FileDescriptorProto()
            fd_proto.ParseFromString(fd_bytes)
            try:
                self._pool.Add(fd_proto)
            except TypeError:
                pass  # Already registered in this pool

    def get_method_input_descriptor(self, service_name: str, method_name: str):
        """Return the MessageDescriptor for the input type of a gRPC method."""
        self._load_file_descriptors_for_symbol(service_name)
        svc_desc = self._pool.FindServiceByName(service_name)
        return svc_desc.FindMethodByName(method_name).input_type

    # ── Method resolution (cached) ────────────────────────────────────────────

    def _resolve_method(self, service_name: str, method_name: str) -> tuple:
        """
        Returns (req_class, resp_class, full_method_path, client_streaming, server_streaming).
        Results are cached after first resolution.
        """
        cache_key = f"{service_name}/{method_name}"
        if cache_key in self._method_cache:
            return self._method_cache[cache_key]

        with self._lock:
            if cache_key in self._method_cache:
                return self._method_cache[cache_key]

            self._load_file_descriptors_for_symbol(service_name)
            svc_desc = self._pool.FindServiceByName(service_name)
            method_desc = svc_desc.FindMethodByName(method_name)

            req_class  = _get_msg_class(method_desc.input_type)
            resp_class = _get_msg_class(method_desc.output_type)
            full_path  = f"/{service_name}/{method_name}"

            entry = (
                req_class,
                resp_class,
                full_path,
                method_desc.client_streaming,
                method_desc.server_streaming,
            )
            self._method_cache[cache_key] = entry
            logger.debug("Resolved gRPC method %s", full_path)
            return entry

    # ── Invocation ────────────────────────────────────────────────────────────

    def invoke(
        self,
        service_name: str,
        method_name: str,
        request_dict: dict[str, Any],
        metadata: list[tuple[str, str]] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """
        Invoke a unary gRPC method.

        Args:
            service_name:  Fully qualified service name, e.g. "search.SearchService"
            method_name:   Method name, e.g. "Search"
            request_dict:  Request payload as a plain Python dict (JSON-compatible)
            metadata:      Optional list of (key, value) gRPC metadata tuples
            timeout:       Call timeout in seconds (default: self.default_timeout)

        Returns:
            Response as a plain Python dict

        Raises:
            InvocationError on any gRPC or serialisation failure
        """
        req_class, resp_class, full_path, client_streaming, server_streaming = \
            self._resolve_method(service_name, method_name)

        if client_streaming or server_streaming:
            raise InvocationError(
                f"{full_path} is a streaming method — use invoke_server_streaming() instead"
            )

        try:
            req_msg = ParseDict(request_dict, req_class())
        except ParseError as e:
            raise InvocationError(f"Invalid request for {full_path}: {e}") from e

        rpc = self._channel.unary_unary(
            full_path,
            request_serializer=req_class.SerializeToString,
            response_deserializer=resp_class.FromString,
        )

        try:
            response = rpc(
                req_msg,
                timeout=timeout if timeout is not None else self.default_timeout,
                metadata=metadata or [],
            )
        except grpc.RpcError as e:
            raise InvocationError(
                f"gRPC call {full_path} failed [{e.code()}]: {e.details()}",
                grpc_code=e.code(),
            ) from e

        return MessageToDict(
            response,
            preserving_proto_field_name=True,
        )

    def invoke_server_streaming(
        self,
        service_name: str,
        method_name: str,
        request_dict: dict[str, Any],
        metadata: list[tuple[str, str]] | None = None,
        timeout: float | None = None,
    ) -> Generator[dict[str, Any], None, None]:
        """
        Invoke a server-streaming gRPC method.
        Yields each response message as a plain Python dict.
        """
        req_class, resp_class, full_path, _, _ = \
            self._resolve_method(service_name, method_name)

        try:
            req_msg = ParseDict(request_dict, req_class())
        except ParseError as e:
            raise InvocationError(f"Invalid request for {full_path}: {e}") from e

        rpc = self._channel.unary_stream(
            full_path,
            request_serializer=req_class.SerializeToString,
            response_deserializer=resp_class.FromString,
        )

        try:
            for resp in rpc(
                req_msg,
                timeout=timeout if timeout is not None else self.default_timeout,
                metadata=metadata or [],
            ):
                yield MessageToDict(
                    resp,
                    preserving_proto_field_name=True,
                    including_default_value_fields=True,
                )
        except grpc.RpcError as e:
            raise InvocationError(
                f"gRPC streaming call {full_path} failed [{e.code()}]: {e.details()}",
                grpc_code=e.code(),
            ) from e

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def close(self) -> None:
        self._channel.close()
        logger.debug("Closed gRPC channel to %s", self.address)

    def __enter__(self) -> "DynamicGrpcClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_credentials(
    tls: bool, ca_cert_path: str | None
) -> grpc.ChannelCredentials | None:
    if not tls:
        return None
    if ca_cert_path:
        with open(ca_cert_path, "rb") as f:
            root_certs = f.read()
        return grpc.ssl_channel_credentials(root_certificates=root_certs)
    return grpc.ssl_channel_credentials()
