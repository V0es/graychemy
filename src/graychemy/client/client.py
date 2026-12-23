"""Stream, export and aggregate Graylog messages with an asynchronous client."""

from collections.abc import AsyncGenerator
from contextlib import aclosing
from os import PathLike
from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel, ValidationError

from graychemy.adapters.graylog7 import Graylog7Adapter
from graychemy.client.transport import Transport
from graychemy.exceptions import ResultValidationError
from graychemy.export.files import export
from graychemy.model.base import GraylogModel
from graychemy.query.aggregate import Aggregate
from graychemy.query.select import Select


class GraylogClient:
    """Execute searches through a shared asynchronous HTTP connection pool.

    Use the client inside async with. A client can only be entered once.

    Examples:
        async with GraylogClient(url=url, token=token) as client:
            async for row in client.stream(select(PaymentLog).limit(10)):
                print(row.status)
    """

    def __init__(
        self,
        url: str,
        token: str,
        timeout: float = 30,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Configure the connection pool for subsequent searches.

        Args:
            url: Graylog REST API base URL including the /api path.
            token: Access token with search permission for the requested streams.
            timeout: HTTP timeout in seconds, defaulting to 30.
            transport: Optional HTTP backend, such as httpx.MockTransport for tests.
        """
        self._transport = Transport(url, token, timeout, transport)
        self._adapter = Graylog7Adapter(self._transport)
        self._open = False
        self._closed = False

    async def __aenter__(self) -> Self:
        """Open the client for use within a single async context.

        Returns:
            This client, ready to execute queries.

        Raises:
            RuntimeError: The client has already been entered or closed.
        """
        if self._open or self._closed:
            raise RuntimeError("GraylogClient can only be entered once")
        self._open = True
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close active responses and release the connection pool.

        Args:
            exc_type: Exception class if the context exited with an error.
            exc: Exception raised inside the context, if any.
            traceback: Traceback associated with the exception, if any.
        """
        self._open = False
        self._closed = True
        await self._transport.aclose()

    async def stream[TModel: GraylogModel](self, stmt: Select[TModel]) -> AsyncGenerator[TModel]:
        """Read and validate query results as they are consumed.

        Compilation and the HTTP request begin on first iteration. The relative
        time range is fixed at that point. Queries are never automatically retried.
        Use contextlib.aclosing when stopping iteration early to close the response
        promptly.

        Args:
            stmt: Query defining the model, conditions and result limits.

        Yields:
            Validated instances of the selected model.

        Raises:
            RuntimeError: The client is outside its async context.
            CompileError: A field or value cannot be compiled.
            ModelError: Selected field names are empty or duplicated.
            UnsupportedQueryError: Sorting requires a limit of at most 10,000.
            GraylogAPIError: Graylog rejects the request.
            TransportError: The request fails or times out.
            ResponseError: The response has an invalid schema or encoding.
            ResultValidationError: A record fails model validation. Its one-based
                position is attached to the error and the original exception is
                preserved as its cause.
        """
        if not self._open:
            raise RuntimeError("Use GraylogClient inside async with")
        position = 0
        async with aclosing(self._adapter.records(stmt.compile())) as records:
            async for record in records:
                position += 1
                try:
                    model = stmt.model.model_validate(record)
                except ValidationError as exc:
                    raise ResultValidationError(position) from exc
                yield model
                if not self._open:
                    return

    async def batches[TModel: GraylogModel](
        self, stmt: Select[TModel], *, size: int
    ) -> AsyncGenerator[list[TModel]]:
        """Read a search lazily in batches of validated models.

        Iteration starts the search and fixes the time range. The query's limit
        applies across batches. Use contextlib.aclosing when exiting early to
        release the underlying response promptly.

        Args:
            stmt: Search defining the model, filters, ordering and total limit.
            size: Positive number of models per batch, independent of HTTP chunks.

        Yields:
            Independent, nonempty lists in stream order. The last list may be
            shorter after successful completion. An error discards the unfinished
            batch and propagates the original stream exception.

        Raises:
            TypeError: Size is a boolean or another non-integer value.
            ValueError: Size is zero or negative.
            RuntimeError: The client is outside its context or closes mid-search.
            ResultValidationError: A model fails validation. Its one-based position
                counts from the beginning of the search.

        Examples:
            async for batch in client.batches(stmt, size=500):
                print(len(batch))
        """
        if type(size) is not int:
            raise TypeError("size must be an integer")
        if size <= 0:
            raise ValueError("size must be positive")
        async with aclosing(self.stream(stmt)) as rows:
            batch: list[TModel] = []
            async for row in rows:
                batch.append(row)
                if len(batch) == size:
                    yield batch
                    batch = []
            if not self._open:
                raise RuntimeError("Client closed during batch iteration")
            if batch:
                yield batch

    async def export_csv[TModel: GraylogModel](
        self,
        stmt: Select[TModel],
        path: str | PathLike[str],
        *,
        by_alias: bool = False,
        overwrite: bool = False,
    ) -> int:
        """Export validated search results to a UTF-8 CSV file.

        Write a header in model field order even when the search is empty.
        Pydantic JSON serialization runs before CSV quoting. Nested lists and
        objects become JSON strings, and None becomes an empty cell. The file
        is published atomically after the last batch has been written.

        Args:
            stmt: Search whose filters, ordering and total limit apply to the file.
            path: Destination in an existing directory.
            by_alias: Use Pydantic serialization aliases instead of attribute names.
            overwrite: Replace an existing file on success. The default protects
                existing files and requires filesystem support for hard links.

        Returns:
            Number of models written, excluding the header.

        Raises:
            ExportError: A column name is duplicated, serialization or file I/O
                fails, or the destination exists and overwrite is false. The
                original exception is available as the cause.
            RuntimeError: The client is outside its context or closes mid-search.
            ResultValidationError: A record fails validation.
            GraychemyError: The underlying search fails during compilation,
                transport or response decoding.
            asyncio.CancelledError: The caller cancels the export. Cleanup waits
                for any file operation already in progress.
        """
        return await export(
            self.batches(stmt, size=500),
            stmt.model,
            path,
            "csv",
            by_alias=by_alias,
            overwrite=overwrite,
        )

    async def export_jsonl[TModel: GraylogModel](
        self,
        stmt: Select[TModel],
        path: str | PathLike[str],
        *,
        by_alias: bool = False,
        overwrite: bool = False,
    ) -> int:
        """Export validated search results as newline-delimited UTF-8 JSON.

        Serialize each model with Pydantic and publish the completed file
        atomically. An empty search produces a zero-byte file.

        Args:
            stmt: Search whose filters, ordering and total limit apply to the file.
            path: Destination in an existing directory.
            by_alias: Use Pydantic serialization aliases instead of attribute names.
            overwrite: Replace an existing file on success. The default protects
                existing files and requires filesystem support for hard links.

        Returns:
            Number of JSON objects written, one per line.

        Raises:
            ExportError: A model cannot be serialized as an object, file I/O
                fails, or the destination exists and overwrite is false. The
                original exception is available as the cause.
            RuntimeError: The client is outside its context or closes mid-search.
            ResultValidationError: A record fails validation.
            GraychemyError: The underlying search fails during compilation,
                transport or response decoding.
            asyncio.CancelledError: The caller cancels the export. Cleanup waits
                for any file operation already in progress.
        """
        return await export(
            self.batches(stmt, size=500),
            stmt.model,
            path,
            "jsonl",
            by_alias=by_alias,
            overwrite=overwrite,
        )

    async def aggregate[TModel: GraylogModel, TResult: BaseModel](
        self, stmt: Aggregate[TModel, TResult]
    ) -> list[TResult]:
        """Compute grouped metrics in Graylog and validate the result rows.

        The client fixes the time range once and buffers the grouped response.
        Each group limit applies within its parent. Graylog may omit groups
        beyond that limit or include an extra group for missing field values.

        Args:
            stmt: Aggregation with a result model, at least one grouping level
                and at least one named metric.

        Returns:
            A list of instances of the model selected by to(), in server order.
            No matches produce an empty list.

        Raises:
            RuntimeError: The client is outside its async context.
            UnsupportedQueryError: Groupings or metrics are missing, or multiple
                grouping levels refer to the same Graylog field.
            ModelError: Result field names differ from the requested outputs.
            CompileError: A field or filter value cannot be compiled.
            GraylogAPIError: Graylog rejects the request.
            TransportError: The HTTP request fails or times out.
            ResponseError: The response schema or row widths are invalid.
            ResultValidationError: The first invalid row stops validation. Its
                one-based position and original validation error are preserved.
        """
        if not self._open:
            raise RuntimeError("Use GraylogClient inside async with")
        results: list[TResult] = []
        async with aclosing(self._adapter.aggregate(stmt.compile())) as records:
            async for record in records:
                try:
                    results.append(
                        stmt.result_model.model_validate(record, by_name=True, by_alias=False)
                    )
                except ValidationError as exc:
                    raise ResultValidationError(len(results) + 1) from exc
        return results
