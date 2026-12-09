"""JSON Schema for the joint task-end memory summary."""

_SUMMARY_ITEM = {
    "type": "object",
    "properties": {
        "topic": {"type": "string"},
        "content": {"type": ["string", "null"]},
        "source_refs": {"type": "array", "items": {"type": "string"}},
        "reference": {"type": ["string", "null"]},
        "revision": {"type": ["integer", "null"]},
        "valid_from": {"type": ["string", "null"]},
        "valid_to": {"type": ["string", "null"]},
        "applies_to": {"type": ["string", "null"]},
    },
    "required": ["topic", "content", "source_refs", "reference", "revision",
                 "valid_from", "valid_to", "applies_to"],
    "additionalProperties": False,
}

SUMMARIZE_TURN = {
    "type": "object",
    "properties": {
        "daily_entry": {"type": "string"},
        "definitions": {"type": "array", "items": _SUMMARY_ITEM},
        "preferences": {"type": "array", "items": _SUMMARY_ITEM},
    },
    "required": ["daily_entry", "definitions", "preferences"],
    "additionalProperties": False,
}
