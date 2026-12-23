"""Encode Graylog aggregation requests and decode grouped response rows."""

from collections.abc import Iterator
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from graychemy.compiler.aggregate import CompiledAggregate
from graychemy.exceptions import ResponseError

type Key = tuple[str | None, str | None]


class _Column(BaseModel):
    """Identify a response column by its grouping field or metric operation.

    Attributes:
        column_type: Role of the column in a grouped row.
        field: Graylog source field, omitted for message counts.
        function: Metric operation, omitted for grouping keys.
    """

    column_type: Literal["grouping", "metric"]
    field: str | None = None
    function: str | None = None


class _Response(BaseModel):
    """Validate the tabular structure of a Graylog aggregation response.

    Attributes:
        columns: Ordered column descriptions read from the schema property.
        datarows: Raw values in the order specified by the response schema.
    """

    model_config = ConfigDict(hide_input_in_errors=True)
    columns: list[_Column] = Field(alias="schema")
    datarows: list[list[object]]


def payload(query: CompiledAggregate, timerange: dict[str, str]) -> dict[str, object]:
    # Request identical operations once, even if multiple outputs use the value.
    """Build the JSON body for POST /api/search/aggregate.

    Args:
        query: Compiled search with ordered grouping levels and named metrics.
        timerange: Absolute Graylog interval resolved once for this execution.

    Returns:
        Request parameters using Graylog field names. Each distinct function
        and field pair appears once, even when several result fields use it.
    """
    metrics = dict.fromkeys((func, field) for _, func, field in query.metrics)
    return {
        "query": query.search.query,
        "streams": query.search.streams,
        "timerange": timerange,
        "group_by": [{"field": field, "limit": limit} for _, field, limit in query.groups],
        "metrics": [
            {"function": func, "field": field} if field is not None else {"function": func}
            for func, field in metrics
        ],
    }


def decode(data: bytes, query: CompiledAggregate) -> Iterator[dict[str, object]]:
    """Map grouped JSON rows to result fields using the server's column order.

    Args:
        data: Complete JSON response body from the aggregation endpoint.
        query: Compiled query defining the expected columns and output names.

    Yields:
        One mapping per row in server order. Identical operations populate all
        their requested names. A dash becomes None for numeric field metrics,
        while grouping keys and numeric zeros retain their original values.

    Raises:
        ResponseError: JSON is malformed, the schema contains missing, extra
            or inconsistent columns, or a row has an unexpected width.
    """
    try:
        result = _Response.model_validate_json(data)
    except ValidationError as exc:
        raise ResponseError("Invalid Graylog aggregation response") from exc
    outputs: dict[Key, list[str]] = {(None, field): [name] for name, field, _ in query.groups}
    for name, func, field in query.metrics:
        outputs.setdefault((func, field), []).append(name)
    keys: list[Key] = []
    for column in result.columns:
        if (column.column_type == "metric") != (column.function is not None):
            raise ResponseError("Invalid aggregation column")
        keys.append((column.function, column.field))
    if len(keys) != len(outputs) or set(keys) != outputs.keys():
        raise ResponseError("Unexpected Graylog aggregation columns")
    for index, row in enumerate(result.datarows, 1):
        if len(row) != len(keys):
            raise ResponseError(f"Unexpected aggregation column count at record {index}")
        record: dict[str, object] = {}
        for key, value in zip(keys, row, strict=True):
            if key[0] not in (None, "count") and value == "-":
                value = None
            for name in outputs[key]:
                record[name] = value
        yield record
