"""
Tests for protobuf descriptor → JSON Schema conversion.
Uses real protobuf descriptors created programmatically (no .proto files needed).
"""
from __future__ import annotations

import pytest
from google.protobuf import descriptor_pb2, descriptor_pool, descriptor
from google.protobuf.descriptor import FieldDescriptor

from gateway.grpc_client.schema import descriptor_to_json_schema, _WELL_KNOWN_TYPES


def _make_simple_descriptor(fields: list[tuple[str, int]]):
    """
    Build a minimal MessageDescriptor programmatically.
    fields: list of (name, proto_type) e.g. [("query", TYPE_STRING)]
    """
    pool = descriptor_pool.DescriptorPool()
    file_proto = descriptor_pb2.FileDescriptorProto()
    file_proto.name = "test.proto"
    file_proto.syntax = "proto3"
    file_proto.package = "test"

    msg_proto = file_proto.message_type.add()
    msg_proto.name = "TestMessage"
    for i, (name, ftype) in enumerate(fields, start=1):
        f = msg_proto.field.add()
        f.name = name
        f.number = i
        f.type = ftype
        f.label = FieldDescriptor.LABEL_OPTIONAL

    pool.Add(file_proto)
    return pool.FindMessageTypeByName("test.TestMessage")


class TestScalarFields:
    def test_string_field(self):
        desc = _make_simple_descriptor([("name", FieldDescriptor.TYPE_STRING)])
        schema = descriptor_to_json_schema(desc)
        assert schema["properties"]["name"]["type"] == "string"

    def test_bool_field(self):
        desc = _make_simple_descriptor([("active", FieldDescriptor.TYPE_BOOL)])
        schema = descriptor_to_json_schema(desc)
        assert schema["properties"]["active"]["type"] == "boolean"

    def test_int32_field(self):
        desc = _make_simple_descriptor([("count", FieldDescriptor.TYPE_INT32)])
        schema = descriptor_to_json_schema(desc)
        assert schema["properties"]["count"]["type"] == "integer"

    def test_int64_as_string(self):
        # int64 must be string in JSON (precision loss risk)
        desc = _make_simple_descriptor([("big_id", FieldDescriptor.TYPE_INT64)])
        schema = descriptor_to_json_schema(desc)
        assert schema["properties"]["big_id"]["type"] == "string"
        assert schema["properties"]["big_id"]["format"] == "int64"

    def test_float_field(self):
        desc = _make_simple_descriptor([("score", FieldDescriptor.TYPE_FLOAT)])
        schema = descriptor_to_json_schema(desc)
        assert schema["properties"]["score"]["type"] == "number"

    def test_bytes_field(self):
        desc = _make_simple_descriptor([("data", FieldDescriptor.TYPE_BYTES)])
        schema = descriptor_to_json_schema(desc)
        assert schema["properties"]["data"]["format"] == "byte"


class TestRepeatedFields:
    def test_repeated_string_becomes_array(self):
        pool = descriptor_pool.DescriptorPool()
        file_proto = descriptor_pb2.FileDescriptorProto()
        file_proto.name = "repeated_test.proto"
        file_proto.syntax = "proto3"
        file_proto.package = "rtest"

        msg = file_proto.message_type.add()
        msg.name = "ListMsg"
        f = msg.field.add()
        f.name = "tags"
        f.number = 1
        f.type = FieldDescriptor.TYPE_STRING
        f.label = FieldDescriptor.LABEL_REPEATED

        pool.Add(file_proto)
        desc = pool.FindMessageTypeByName("rtest.ListMsg")
        schema = descriptor_to_json_schema(desc)

        assert schema["properties"]["tags"]["type"] == "array"
        assert schema["properties"]["tags"]["items"]["type"] == "string"


class TestWellKnownTypes:
    def test_timestamp_maps_to_date_time_string(self):
        schema = _WELL_KNOWN_TYPES["google.protobuf.Timestamp"]
        assert schema["type"] == "string"
        assert schema["format"] == "date-time"

    def test_struct_maps_to_object(self):
        schema = _WELL_KNOWN_TYPES["google.protobuf.Struct"]
        assert schema["type"] == "object"

    def test_duration_maps_to_string(self):
        schema = _WELL_KNOWN_TYPES["google.protobuf.Duration"]
        assert schema["type"] == "string"


class TestSchemaShape:
    def test_schema_has_type_object(self):
        desc = _make_simple_descriptor([("x", FieldDescriptor.TYPE_STRING)])
        schema = descriptor_to_json_schema(desc)
        assert schema["type"] == "object"

    def test_schema_has_properties_key(self):
        desc = _make_simple_descriptor([("x", FieldDescriptor.TYPE_INT32)])
        schema = descriptor_to_json_schema(desc)
        assert "properties" in schema

    def test_empty_message_has_empty_properties(self):
        desc = _make_simple_descriptor([])
        schema = descriptor_to_json_schema(desc)
        assert schema["properties"] == {}
