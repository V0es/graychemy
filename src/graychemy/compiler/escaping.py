"""Validate Graylog field names and escape search literals."""

import math
import re
from datetime import UTC, datetime

from graychemy.exceptions import CompileError
from graychemy.expression.nodes import Scalar


def field_name(name: str) -> str:
    """Validate a Graylog field name before inserting it into a query.

    Args:
        name: Field name or model alias.

    Returns:
        The unchanged validated name.

    Raises:
        CompileError: The name contains unsupported characters or is reserved.
    """
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name) or name in {
        "_exists_",
        "_missing_",
    }:
        raise CompileError(f"Invalid Graylog field name: {name!r}")
    return name


def _quoted(text: str) -> str:
    # Lucene treats operators as text inside a quoted phrase.
    """Quote a string as a single Graylog search phrase.

    Args:
        text: Raw string supplied by the caller.

    Returns:
        A double-quoted phrase with embedded quotes and backslashes escaped.
    """
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def literal(value: Scalar, *, in_range: bool = False) -> str:
    """Encode a Python value as a Graylog search literal.

    Args:
        value: String, number, boolean or timezone-aware datetime.
        in_range: Whether the literal is used as a comparison bound.

    Returns:
        Escaped search text, with datetime values normalized to UTC.

    Raises:
        CompileError: A datetime is naive or a number is non-finite.
    """
    if isinstance(value, str):
        return _quoted(value)
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise CompileError("Datetime literals must be timezone-aware")
        return _quoted(value.astimezone(UTC).isoformat().replace("+00:00", "Z"))
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and not math.isfinite(value):
        raise CompileError("Numeric literals must be finite")
    number = str(value)
    if not in_range and number.startswith("-"):
        return "\\" + number
    return number
