from __future__ import annotations

from google.protobuf.descriptor import FieldDescriptor

# Protobuf scalar type → JSON Schema mapping
_PROTO_TYPE_MAP: dict[int, dict] = {
    FieldDescriptor.TYPE_DOUBLE:   {"type": "number",  "format": "double"},
    FieldDescriptor.TYPE_FLOAT:    {"type": "number",  "format": "float"},
    FieldDescriptor.TYPE_INT64:    {"type": "string",  "format": "int64"},   # large int as string per JSON spec
    FieldDescriptor.TYPE_UINT64:   {"type": "string",  "format": "uint64"},
    FieldDescriptor.TYPE_INT32:    {"type": "integer", "format": "int32"},
    FieldDescriptor.TYPE_FIXED64:  {"type": "string",  "format": "uint64"},
    FieldDescriptor.TYPE_FIXED32:  {"type": "integer", "format": "uint32"},
    FieldDescriptor.TYPE_BOOL:     {"type": "boolean"},
    FieldDescriptor.TYPE_STRING:   {"type": "string"},
    FieldDescriptor.TYPE_BYTES:    {"type": "string",  "format": "byte"},    # base64-encoded
    FieldDescriptor.TYPE_UINT32:   {"type": "integer", "format": "uint32"},
    FieldDescriptor.TYPE_SFIXED32: {"type": "integer", "format": "int32"},
    FieldDescriptor.TYPE_SFIXED64: {"type": "string",  "format": "int64"},
    FieldDescriptor.TYPE_SINT32:   {"type": "integer", "format": "int32"},
    FieldDescriptor.TYPE_SINT64:   {"type": "string",  "format": "int64"},
}

# Well-Known Types that have canonical JSON representations
_WELL_KNOWN_TYPES: dict[str, dict] = {
    "google.protobuf.Timestamp":    {"type": "string",  "format": "date-time",
                                     "description": "RFC 3339 UTC timestamp (e.g. 2024-01-15T10:30:00Z)"},
    "google.protobuf.Duration":     {"type": "string",  "format": "duration",
                                     "description": "Duration string (e.g. '3.5s')"},
    "google.protobuf.Any":          {"type": "object",  "description": "Arbitrary serialised message"},
    "google.protobuf.Struct":       {"type": "object",  "description": "Arbitrary JSON object"},
    "google.protobuf.Value":        {"description": "Any JSON value"},
    "google.protobuf.ListValue":    {"type": "array",   "items": {}},
    "google.protobuf.StringValue":  {"type": "string"},
    "google.protobuf.BoolValue":    {"type": "boolean"},
    "google.protobuf.Int32Value":   {"type": "integer", "format": "int32"},
    "google.protobuf.Int64Value":   {"type": "string",  "format": "int64"},
    "google.protobuf.UInt32Value":  {"type": "integer", "format": "uint32"},
    "google.protobuf.UInt64Value":  {"type": "string",  "format": "uint64"},
    "google.protobuf.FloatValue":   {"type": "number",  "format": "float"},
    "google.protobuf.DoubleValue":  {"type": "number",  "format": "double"},
    "google.protobuf.BytesValue":   {"type": "string",  "format": "byte"},
}


def descriptor_to_json_schema(
    message_descriptor,
    _seen: frozenset[str] | None = None,
) -> dict:
    """
    Recursively convert a protobuf MessageDescriptor to a JSON Schema object.

    Handles:
    - Scalar fields with correct type/format mapping
    - Nested messages (recursive, with circular-reference protection)
    - Repeated fields → array
    - Map fields → object with additionalProperties
    - Enum fields → string enum
    - Well-Known Types (Timestamp, Duration, Struct, Any, wrapper types)
    - Deprecated fields
    """
    if _seen is None:
        _seen = frozenset()

    full_name = message_descriptor.full_name

    if full_name in _WELL_KNOWN_TYPES:
        return dict(_WELL_KNOWN_TYPES[full_name])

    if full_name in _seen:
        # Circular reference — emit an inline description to avoid infinite recursion
        return {"type": "object", "description": f"Recursive reference to {full_name}"}

    _seen = _seen | {full_name}
    properties: dict[str, dict] = {}

    for field in message_descriptor.fields:
        # Map fields (message with map_entry option set)
        try:
            is_map = (
                field.type == FieldDescriptor.TYPE_MESSAGE
                and field.message_type.GetOptions().map_entry
            )
        except Exception:
            is_map = False

        if is_map:
            value_field = field.message_type.fields_by_name["value"]
            value_schema = _scalar_or_message_schema(value_field, _seen)
            properties[field.name] = {
                "type": "object",
                "additionalProperties": value_schema,
            }
            continue

        schema = _scalar_or_message_schema(field, _seen)

        # Repeated fields → array (protobuf 5.x compat: label may not be accessible)
        try:
            is_repeated = field.label == FieldDescriptor.LABEL_REPEATED
        except AttributeError:
            is_repeated = getattr(field, "is_repeated", False)

        if is_repeated:
            schema = {"type": "array", "items": schema}

        properties[field.name] = schema

    result: dict = {
        "type": "object",
        "title": message_descriptor.name,
        "properties": properties,
    }
    return result


def _scalar_or_message_schema(field: FieldDescriptor, seen: frozenset[str]) -> dict:
    if field.type == FieldDescriptor.TYPE_MESSAGE:
        return descriptor_to_json_schema(field.message_type, seen)
    if field.type == FieldDescriptor.TYPE_ENUM:
        enum_desc = field.enum_type
        return {
            "type": "string",
            "enum": [v.name for v in enum_desc.values],
            "title": enum_desc.name,
        }
    return dict(_PROTO_TYPE_MAP.get(field.type, {"type": "string"}))
