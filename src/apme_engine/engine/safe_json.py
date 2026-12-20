"""Safe decoding helpers for JSON artifacts serialized with jsonpickle."""

from __future__ import annotations

import json
from collections.abc import Iterable

import jsonpickle
from jsonpickle import tags as jsonpickle_tags


class UnsafeJSONError(ValueError):
    """Raised when serialized JSON contains a disallowed jsonpickle tag or class."""


MAX_JSON_BYTES = 50 * 1024 * 1024
_ALLOWED_INERT_TAGS = frozenset({"py/tuple", "py/set", "py/id", "py/ref", "py/b64"})
_SAFE_OBJECT_CLASSES = frozenset({"datetime.date", "datetime.datetime", "datetime.time"})
_SAFE_TYPE_NAMES = frozenset(
    {
        "datetime.date",
        "datetime.datetime",
        "datetime.time",
        "datetime.timedelta",
        "builtins.frozenset",
    }
)
_SAFE_REDUCE_TYPES = frozenset({"datetime.timedelta", "builtins.frozenset"})
_JSONPICKLE_TAGS: frozenset[str] = frozenset(
    [
        *(value for name, value in vars(jsonpickle_tags).items() if name.isupper() and isinstance(value, str)),
        *jsonpickle_tags.RESERVED,
    ]
)
_MAX_NESTING_DEPTH = 256


def _qualified_class_name(cls: type[object]) -> str:
    """Return the jsonpickle class identifier for a Python class.

    Args:
        cls: Class to identify.

    Returns:
        Fully qualified class name.
    """
    return f"{cls.__module__}.{cls.__qualname__}"


def _validate_payload(value: object, allowed_class_names: frozenset[str]) -> None:
    """Reject executable pickle tags and non-allowlisted object classes.

    Args:
        value: Parsed JSON value to inspect.
        allowed_class_names: jsonpickle identifiers permitted for ``py/object``.

    Raises:
        UnsafeJSONError: If the payload contains an unsupported tag, class, or
            nesting depth.
    """
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > _MAX_NESTING_DEPTH:
            raise UnsafeJSONError("JSON payload exceeds maximum nesting depth")
        if isinstance(current, dict):
            for key, child in current.items():
                if isinstance(key, str) and key in _JSONPICKLE_TAGS:
                    if key == "py/object":
                        if not isinstance(child, str) or (
                            child not in allowed_class_names and child not in _SAFE_OBJECT_CLASSES
                        ):
                            raise UnsafeJSONError(f"Disallowed jsonpickle class: {child!r}")
                    elif key == "py/type":
                        if not isinstance(child, str) or child not in _SAFE_TYPE_NAMES:
                            raise UnsafeJSONError(f"Disallowed jsonpickle type: {child!r}")
                    elif key == "py/reduce":
                        if not isinstance(child, list) or not 2 <= len(child) <= 5:
                            raise UnsafeJSONError("Disallowed jsonpickle reduce payload")
                        target = child[0]
                        if (
                            not isinstance(target, dict)
                            or set(target) != {"py/type"}
                            or target.get("py/type") not in _SAFE_REDUCE_TYPES
                        ):
                            raise UnsafeJSONError("Disallowed jsonpickle reduce target")
                    elif key not in _ALLOWED_INERT_TAGS:
                        raise UnsafeJSONError(f"Disallowed jsonpickle tag: {key!r}")
                stack.append((child, depth + 1))
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)


def decode_allowed_json(
    json_str: str,
    allowed_classes: Iterable[type[object]],
    *,
    max_bytes: int = MAX_JSON_BYTES,
) -> object:
    """Decode jsonpickle JSON while restricting classes and rejecting code tags.

    Only plain JSON values, inert tuple/set/bytes/reference containers, safe
    datetime/frozenset reductions, and explicit ``py/object`` instances from
    *allowed_classes* or the supported datetime classes are accepted. Code
    tags such as ``py/function``, unsafe ``py/reduce`` targets, and arbitrary
    classes are rejected before jsonpickle can execute or import anything.

    Args:
        json_str: Serialized JSON text.
        allowed_classes: Classes that payloads may instantiate.
        max_bytes: Maximum UTF-8 payload size accepted.

    Returns:
        Decoded Python value.

    Raises:
        UnsafeJSONError: If parsing fails or the payload contains a disallowed
            tag, class, excessive size, or excessive nesting.
    """
    if not isinstance(json_str, str):
        raise UnsafeJSONError("Invalid JSON payload")
    if len(json_str) > max_bytes or (not json_str.isascii() and len(json_str.encode("utf-8")) > max_bytes):
        raise UnsafeJSONError("JSON payload exceeds size limit")
    classes = tuple(dict.fromkeys(allowed_classes))
    allowed_names = frozenset(_qualified_class_name(cls) for cls in classes)
    try:
        payload = json.loads(json_str)
    except (TypeError, ValueError, RecursionError) as exc:
        raise UnsafeJSONError("Invalid JSON payload") from exc
    _validate_payload(payload, allowed_names)
    try:
        unpickler = jsonpickle.unpickler.Unpickler(safe=True, on_missing="error")
        return unpickler.restore(
            payload,
            classes={_qualified_class_name(cls): cls for cls in classes},
        )
    except Exception as exc:
        raise UnsafeJSONError("Failed to decode JSON payload") from exc
