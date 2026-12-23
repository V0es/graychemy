import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from traceback import format_exception

import httpx
import pytest
from pydantic import Field, ValidationError

from graychemy import (
    AuthenticationError,
    GraylogAPIError,
    GraylogClient,
    GraylogModel,
    GraylogTimeoutError,
    Mapped,
    PermissionDeniedError,
    ResponseError,
    ResultValidationError,
    SearchError,
    TransportError,
    UnsupportedQueryError,
    desc,
    select,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "graylog72"
pytestmark = pytest.mark.asyncio


class Log(GraylogModel):
    sequence: Mapped[int]
    timestamp: Mapped[datetime]
    status: Mapped[int] = Field(alias="http_status")
    note: Mapped[str]
    optional: Mapped[str]


class Item(GraylogModel):
    sequence: Mapped[int]


def client(handler: Callable[[httpx.Request], httpx.Response]) -> GraylogClient:
    return GraylogClient(
        url="https://example.test/api",
        token="test-placeholder",
        timeout=7,
        transport=httpx.MockTransport(handler),
    )


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.closed = False
        self.read = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            self.read += 1
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


async def test_search_request_and_reuse() -> None:
    start = datetime(2026, 12, 22, tzinfo=UTC)
    end = start + timedelta(days=1)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST"
        assert request.url.path == "/api/search/messages"
        assert request.headers["Accept"] == "application/json"
        assert request.headers["X-Requested-By"] == "graychemy"
        assert request.headers["Authorization"].startswith("Basic ")
        assert request.extensions["timeout"]["read"] == 7
        assert json.loads(request.content) == {
            "query": "http_status:>=200",
            "fields": ["sequence", "timestamp", "http_status", "note", "optional"],
            "timerange": {
                "type": "absolute",
                "from": "2026-12-22T00:00:00.000+00:00",
                "to": "2026-12-23T00:00:00.000+00:00",
            },
            "streams": ["a"],
            "size": 1,
            "sort": "http_status",
            "sort_order": "desc",
        }
        return httpx.Response(200, content=(FIXTURES / "search.response.json").read_bytes())

    stmt = select(Log).where(Log.status >= 200).between(start, end).streams("a")
    stmt = stmt.order_by(desc(Log.status)).limit(1)
    async with client(handler) as api:
        stream = api.stream(stmt)
        assert not requests
        assert [row.status async for row in stream] == [200]
        assert [row.sequence async for row in api.stream(stmt)] == [0]
    assert len(requests) == 2


async def test_export_byte_fragments() -> None:
    raw = (FIXTURES / "export.response.csv").read_bytes()
    chunks = Chunks(*(raw[i : i + 1] for i in range(len(raw))))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/views/search/messages"
        assert request.headers["Accept"] == "text/csv"
        body = json.loads(request.content)
        assert body["query_string"] == {"type": "elasticsearch", "query_string": "*"}
        assert body["fields_in_order"][2] == "http_status"
        assert "limit" not in body
        interval = body["timerange"]
        assert interval["type"] == "absolute"
        delta = datetime.fromisoformat(interval["to"]) - datetime.fromisoformat(interval["from"])
        assert delta == timedelta(hours=1)
        return httpx.Response(200, stream=chunks)

    async with client(handler) as api:
        rows = [row async for row in api.stream(select(Log))]
        assert chunks.closed
    assert len(rows) == 2
    assert rows[1].note == 'Тест, "CSV"\nстрока'
    assert rows[0].optional == ""
    assert rows[1].sequence == 1


@pytest.mark.parametrize(
    "status,error",
    [
        (401, AuthenticationError),
        (403, PermissionDeniedError),
        (400, SearchError),
        (422, SearchError),
        (500, GraylogAPIError),
    ],
)
async def test_api_error(status: int, error: type[GraylogAPIError]) -> None:
    chunks = Chunks(b"private-body")
    async with client(lambda _: httpx.Response(status, stream=chunks)) as api:
        with pytest.raises(error) as caught:
            await anext(api.stream(select(Item)))
        assert chunks.closed and chunks.read == 0
    assert caught.value.status_code == status
    assert isinstance(caught.value.__cause__, httpx.HTTPStatusError)
    trace = "".join(format_exception(caught.value))
    assert "private-body" not in trace and "test-placeholder" not in trace


@pytest.mark.parametrize(
    "cause,error",
    [
        (httpx.ConnectError, TransportError),
        (httpx.ReadTimeout, GraylogTimeoutError),
    ],
)
async def test_transport_error(
    cause: type[httpx.RequestError], error: type[TransportError]
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise cause("unavailable", request=request)

    async with client(fail) as api:
        with pytest.raises(error) as caught:
            await anext(api.stream(select(Item)))
        assert isinstance(caught.value.__cause__, cause)


@pytest.mark.parametrize(
    "data",
    [
        b"invalid",
        b"{}",
        b'{"schema":[],"datarows":[]}',
        b'{"schema":[{"field":"sequence"}],"datarows":[[]]}',
    ],
)
async def test_bad_json(data: bytes) -> None:
    async with client(lambda _: httpx.Response(200, content=data)) as api:
        with pytest.raises(ResponseError):
            await anext(api.stream(select(Item).limit(1)))


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"other\n",
        b"sequence\n1,2",
        b'sequence\n"unfinished',
        b"sequence\n\xff",
    ],
)
async def test_bad_csv(data: bytes) -> None:
    chunks = Chunks(data)
    async with client(lambda _: httpx.Response(200, stream=chunks)) as api:
        with pytest.raises(ResponseError):
            await anext(api.stream(select(Item)))
        assert chunks.closed


async def test_sort_window() -> None:
    def fail(_: httpx.Request) -> httpx.Response:
        pytest.fail("Unsupported sort must fail before sending a request")

    async with client(fail) as api:
        stmt = select(Item).order_by(desc(Item.sequence))
        for query in (stmt, stmt.limit(10001)):
            with pytest.raises(UnsupportedQueryError):
                await anext(api.stream(query))


async def test_validation_stops_stream() -> None:
    chunks = Chunks(b"sequence\n1\n", b"private-value\n", b"3\n")
    async with client(lambda _: httpx.Response(200, stream=chunks)) as api:
        stream = api.stream(select(Item))
        assert (await anext(stream)).sequence == 1
        assert chunks.read == 1
        with pytest.raises(ResultValidationError) as caught:
            await anext(stream)
        assert caught.value.position == 2
        assert isinstance(caught.value.__cause__, ValidationError)
        assert "private-value" not in "".join(format_exception(caught.value))
        assert chunks.read == 2 and chunks.closed


async def test_close_and_context_exit() -> None:
    first = Chunks(b"sequence\n1\n", b"2\n")
    second = Chunks(b"sequence\n1\n", b"2\n")
    responses = iter((first, second))
    async with client(lambda _: httpx.Response(200, stream=next(responses))) as api:
        async with aclosing(api.stream(select(Item))) as stream:
            await anext(stream)
        assert first.closed and first.read == 1
        pending = api.stream(select(Item))
        await anext(pending)
    assert second.closed and second.read == 1
    await pending.aclose()


async def test_cancel() -> None:
    started = asyncio.Event()

    class Blocked(Chunks):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"sequence\n"
            started.set()
            await asyncio.Event().wait()

    chunks = Blocked()
    async with client(lambda _: httpx.Response(200, stream=chunks)) as api:
        task = asyncio.ensure_future(anext(api.stream(select(Item))))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert chunks.closed


async def test_disconnect_after_first_record() -> None:
    class Broken(Chunks):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"sequence\n1\n"
            raise httpx.ReadError("disconnected")

    chunks = Broken()
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=chunks)

    async with client(handler) as api:
        stream = api.stream(select(Item))
        assert (await anext(stream)).sequence == 1
        with pytest.raises(TransportError) as caught:
            await anext(stream)
        assert isinstance(caught.value.__cause__, httpx.ReadError)
        assert chunks.closed and calls == 1


async def test_export_limit_stops_before_extra_block() -> None:
    chunks = Chunks(b"sequence\n" + b"1\n" * 10002, b"unexpected\n")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/views/search/messages"
        assert json.loads(request.content)["limit"] == 10001
        return httpx.Response(200, stream=chunks)

    async with client(handler) as api:
        count = 0
        async for _ in api.stream(select(Item).limit(10001)):
            count += 1
        assert count == 10001
        assert chunks.closed and chunks.read == 1


async def test_empty_csv_export() -> None:
    async with client(
        lambda _: httpx.Response(200, headers={"Content-Type": "text/csv; charset=utf-8"})
    ) as api:
        assert [row async for row in api.stream(select(Item))] == []
