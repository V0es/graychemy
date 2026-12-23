"""Execute searches and aggregations against the Graylog 7 REST API."""

import csv
from collections.abc import AsyncGenerator
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from graychemy.adapters import aggregation
from graychemy.client.transport import Transport
from graychemy.compiler.aggregate import CompiledAggregate
from graychemy.compiler.compiler import CompiledQuery
from graychemy.exceptions import ModelError, ResponseError, UnsupportedQueryError
from graychemy.query.timerange import RelativeRange, TimeRange

_WINDOW = 10_000
type Record = dict[str, object]


class _Field(BaseModel):
    """Validate a field entry in the JSON response schema."""

    model_config = ConfigDict(hide_input_in_errors=True)
    field: str


class _SearchResponse(BaseModel):
    """Validate the column schema and data rows of a JSON search response."""

    model_config = ConfigDict(hide_input_in_errors=True)
    columns: list[_Field] = Field(alias="schema")
    datarows: list[list[object]]


def _timerange(interval: TimeRange) -> dict[str, str]:
    """Resolve an interval into Graylog absolute-time parameters.

    Args:
        interval: Fixed endpoints or a lookback duration.

    Returns:
        A mapping with type, from and to keys. Endpoints use UTC with
        millisecond precision. Relative intervals end at the current time.
    """
    if isinstance(interval, RelativeRange):
        end = datetime.now(UTC)
        start = end - interval.duration
    else:
        start, end = interval.start, interval.end
    return {
        "type": "absolute",
        "from": start.isoformat(timespec="milliseconds"),
        "to": end.isoformat(timespec="milliseconds"),
    }


def _check_fields(names: list[str], fields: tuple[str, ...]) -> None:
    """Validate the response projection, allowing reordered columns.

    Args:
        names: Field names received from Graylog.
        fields: Requested field names.

    Raises:
        ResponseError: The number or set of fields differs from the request.
    """
    if len(names) != len(fields) or set(names) != set(fields):
        raise ResponseError("Unexpected Graylog response columns")


async def _json_rows(response: httpx.Response, fields: tuple[str, ...]) -> AsyncGenerator[Record]:
    """Read a JSON search response and validate its tabular schema.

    Args:
        response: Open HTTP response containing JSON search results.
        fields: Expected field names.

    Yields:
        Records mapped using the column order declared by the response.

    Raises:
        ResponseError: JSON, column names or row widths are invalid.

    Note:
        This route buffers the response and is used only for bounded searches.
    """
    try:
        result = _SearchResponse.model_validate_json(await response.aread())
    except ValidationError as exc:
        raise ResponseError("Invalid Graylog JSON search response") from exc
    names = [column.field for column in result.columns]
    _check_fields(names, fields)
    for index, row in enumerate(result.datarows, 1):
        if len(row) != len(names):
            raise ResponseError(f"Unexpected JSON column count at record {index}")
        yield dict(zip(names, row, strict=True))


async def _lines(response: httpx.Response) -> AsyncGenerator[str]:
    """Decode physical lines without splitting UTF-8 characters across chunks.

    Args:
        response: Open streaming HTTP response.

    Yields:
        Decoded lines with their newline terminators, plus any final
        unterminated line.

    Raises:
        UnicodeDecodeError: A complete line contains invalid UTF-8.
    """
    pending = bytearray()
    async for chunk in response.aiter_bytes():
        start = 0
        while (end := chunk.find(b"\n", start)) >= 0:
            pending.extend(chunk[start : end + 1])
            yield pending.decode("utf-8")
            pending.clear()
            start = end + 1
        pending.extend(chunk[start:])
    if pending:
        yield pending.decode("utf-8")


async def _csv_rows(response: httpx.Response, fields: tuple[str, ...]) -> AsyncGenerator[Record]:
    """Decode CSV incrementally, retaining quoted multiline cells.

    Args:
        response: Open HTTP response containing CSV search results.
        fields: Expected names from the header row.

    Yields:
        Records with string cell values, ready for model validation.

    Raises:
        ResponseError: Encoding, CSV syntax, columns or row widths are invalid.

    Note:
        An empty body with a text/csv content type represents zero matches.
    """
    names: list[str] | None = None
    lines: list[str] = []
    quoted = False
    index = 0
    try:
        async for line in _lines(response):
            lines.append(line)
            # Escaped quotes come in pairs. A newline inside quotes belongs to the cell.
            if line.count('"') % 2:
                quoted = not quoted
            if quoted:
                continue
            row = next(csv.reader(lines, strict=True))
            lines.clear()
            if names is None:
                _check_fields(row, fields)
                names = row
                continue
            index += 1
            if len(row) != len(names):
                raise ResponseError(f"Unexpected CSV column count at record {index}")
            yield dict(zip(names, row, strict=True))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ResponseError(f"Invalid Graylog CSV near record {index + 1}") from exc
    # The export endpoint returns HTTP 200 with no header for zero matches.
    if (
        names is None
        and not lines
        and response.headers.get("content-type", "").split(";")[0] == "text/csv"
    ):
        return
    if names is None or quoted:
        raise ResponseError("Incomplete Graylog CSV response")


class Graylog7Adapter:
    """Execute compiled searches using the supported Graylog 7 endpoints."""

    def __init__(self, transport: Transport) -> None:
        """Bind the adapter to the shared HTTP transport.

        Args:
            transport: Client-owned connection pool used for all Graylog requests.
        """
        self._transport = transport

    async def records(self, query: CompiledQuery) -> AsyncGenerator[Record]:
        """Select a Graylog endpoint and decode records incrementally.

        Args:
            query: Compiled query with field names and execution settings.

        Yields:
            Raw records keyed by Graylog field name. Queries limited to at most
            10,000 records use buffered JSON. Larger or unlimited queries use CSV.

        Raises:
            ModelError: Requested field names are empty or duplicated.
            UnsupportedQueryError: Sorting is requested for the CSV route.
            ResponseError: Returned columns or records are malformed.
        """
        if not query.fields or len(set(query.fields)) != len(query.fields):
            raise ModelError("Search requires distinct, non-empty model fields")
        body: dict[str, object] = {
            "timerange": _timerange(query.time_range),
            "streams": query.streams,
        }
        if query.limit is not None and query.limit <= _WINDOW:
            endpoint = "search/messages"
            accept = "application/json"
            body.update(query=query.query, fields=query.fields, size=query.limit)
            if query.sort is not None:
                body.update(sort=query.sort.column.name, sort_order=query.sort.direction)
            decode = _json_rows
        else:
            if query.sort is not None:
                raise UnsupportedQueryError("Sorting requires a limit of at most 10000 records")
            endpoint = "views/search/messages"
            accept = "text/csv"
            body.update(
                query_string={"type": "elasticsearch", "query_string": query.query},
                fields_in_order=query.fields,
                chunk_size=500,
            )
            if query.limit is not None:
                body["limit"] = query.limit
            decode = _csv_rows

        async with self._transport.post(endpoint, body, accept) as response:
            count = 0
            async for record in decode(response, query.fields):
                yield record
                count += 1
                if count == query.limit:
                    break

    async def aggregate(self, query: CompiledAggregate) -> AsyncGenerator[Record]:
        """Execute a grouped search through the Graylog aggregation endpoint.

        Args:
            query: Compiled search, grouping levels and named metric definitions.

        Yields:
            Rows from the buffered JSON response, keyed by result model attribute.
            The HTTP response is released when iteration finishes or closes.

        Raises:
            GraylogAPIError: Graylog rejects the aggregation request.
            TransportError: The request or response read fails.
            ResponseError: A schema entry or data row cannot be mapped.
        """
        body = aggregation.payload(query, _timerange(query.search.time_range))
        async with self._transport.post("search/aggregate", body, "application/json") as response:
            for record in aggregation.decode(await response.aread(), query):
                yield record
